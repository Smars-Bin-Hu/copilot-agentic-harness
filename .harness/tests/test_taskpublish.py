"""When a task is published: the four moments, with a board and without, the catch-up, the clean of the cloud copy, failures."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

import test_boardserve
from teamcase import TeamCase

from core import tasks, teamfolder
from core.paths import board_serve_file
from modules.task import accept, taskarchive, taskpublish
from modules.task import task as task_ops
from taskcase import SESSION, TASK
from support import ENGINE, payload


def publisher_threads() -> list:
    return [thread for thread in threading.enumerate() if thread.name == "team-publish" and thread.is_alive()]


def until(found, seconds: float = 20.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            if found():
                return True
        except (OSError, ValueError, KeyError):
            pass
        time.sleep(0.02)
    return False


class CommandTests(TeamCase):
    """No board: the commands publish in their own process."""

    def setUp(self) -> None:
        super().setUp()
        self.new(kind="qa")

    def summary(self) -> None:
        accept.deliver(self.root, "job1", "done", todo_open="later")

    def test_with_no_folder_nothing_is_written_and_no_thread_starts(self) -> None:
        self.turn_ends()
        self.summary()
        task_ops.close(self.root, "job1", check_todo=False)
        taskarchive.archive(self.root, ["job1"], to=str(self.shelf), apply=True, keep=True)
        service = taskpublish.Service(self.root)
        service.sync()
        service.touch("job1")
        self.assertEqual(list(self.team.iterdir()), [])
        self.assertIsNone(service.thread)
        self.assertEqual(publisher_threads(), [])
        self.assertFalse(teamfolder.state_path(self.root).exists())

    def test_deliver_close_and_archive_publish_and_a_turn_end_does_not(self) -> None:
        self.use_team()
        self.turn_ends()
        self.assertEqual(self.published(), {}, "a hook never publishes")
        self.summary()
        self.assertEqual(self.card("job1")["status"], "open")
        task_ops.close(self.root, "job1", check_todo=False)
        self.assertEqual((self.card("job1")["status"], self.card("job1")["state"], self.card("job1")["archived_at"]), ("closed", "closed", ""))
        self.assertTrue(self.card("job1")["closed_at"])
        taskarchive.archive(self.root, ["job1"], to=str(self.shelf), apply=True, keep=True)
        self.assertTrue(self.card("job1")["archived_at"])
        self.assertEqual(self.rows()[0]["archived_at"], self.card("job1")["archived_at"])
        self.assertTrue((self.own() / "job1" / "files" / "TASK.md").is_file())

    def test_with_a_board_running_close_leaves_it_to_the_board_and_archive_publishes(self) -> None:
        self.use_team()
        board_serve_file(self.root).parent.mkdir(parents=True, exist_ok=True)
        board_serve_file(self.root).write_text(json.dumps({"port": 1, "core": "hub", "pid": os.getpid()}), encoding="utf-8")
        self.summary()
        task_ops.close(self.root, "job1", check_todo=False)
        self.assertEqual(self.published(), {})
        taskarchive.archive(self.root, ["job1"], to=str(self.shelf), apply=True)
        self.assertTrue(self.card("job1")["archived_at"])

    def test_the_file_of_a_board_that_died_does_not_stop_close(self) -> None:
        self.use_team()
        ended = subprocess.Popen([sys.executable, "-c", ""])
        ended.wait()
        board_serve_file(self.root).parent.mkdir(parents=True, exist_ok=True)
        board_serve_file(self.root).write_text(json.dumps({"port": 1, "core": "hub", "pid": ended.pid}), encoding="utf-8")
        self.summary()
        task_ops.close(self.root, "job1", check_todo=False)
        self.assertEqual(self.card("job1")["status"], "closed")

    def test_a_second_publish_touches_no_file_and_a_change_mid_turn_is_not_a_moment(self) -> None:
        self.use_team()
        taskpublish.publish(self.root, TASK)
        before = self.published()
        with task_ops.locked(self.root, TASK) as data:
            data["domains"] = ["orders"]  # an edit while the agent works: `updated_at` moves, the moment does not
        (self.root / TASK / "TASK.md").write_text("edited\n", encoding="utf-8")
        taskpublish.publish(self.root, TASK)
        self.assertEqual(self.published(), before)
        self.turn_ends()
        taskpublish.publish(self.root, TASK)
        self.assertEqual((self.own() / "job1" / "files" / "TASK.md").read_text(encoding="utf-8"), "edited\n")

    def test_a_failure_is_kept_and_the_next_success_clears_it(self) -> None:
        self.use_team()
        shutil.rmtree(self.team)
        self.summary()
        task_ops.close(self.root, "job1", check_todo=False)
        self.assertEqual(tasks.read(self.root, TASK)["status"], "closed")
        self.assertIn("job1", teamfolder.read_state(self.root)["error"])
        self.assertFalse(self.team.exists(), "a folder that is gone is not made again")
        self.team.mkdir()
        taskpublish.publish(self.root, TASK)
        self.assertEqual(teamfolder.read_state(self.root)["error"], "")
        self.assertEqual(self.card("job1")["status"], "closed")

    def test_what_a_missing_drive_missed_goes_with_the_next_change_of_another_task(self) -> None:
        self.use_team()
        self.new(name="job2", kind="qa")
        self.team.rename(self.shelf)
        service = taskpublish.Service(self.root)
        service._work(False, {"job1"})
        self.assertIn("job1", teamfolder.read_state(self.root)["error"])
        self.shelf.rename(self.team)
        taskpublish.publish(self.root, tasks.find(self.root, "job2"))
        self.assertIn("job1", teamfolder.read_state(self.root)["error"], "job2 going through does not hide it")
        service._work(False, {"job2"})
        self.assertEqual((self.card("job1")["status"], self.card("job2")["status"]), ("open", "open"))
        self.assertEqual(teamfolder.read_state(self.root)["error"], "")

    @unittest.skipIf(os.name == "nt" or not hasattr(os, "geteuid") or os.geteuid() == 0, "needs a folder that refuses a write")
    def test_a_folder_that_cannot_be_written(self) -> None:
        self.use_team()
        os.chmod(self.team, 0o500)
        self.addCleanup(os.chmod, self.team, 0o700)
        task_ops.close(self.root, "job1", check_todo=False)
        self.assertEqual(tasks.read(self.root, TASK)["status"], "closed")
        self.assertTrue(teamfolder.read_state(self.root)["error"])

    def test_the_catch_up_runs_once_and_again_for_another_folder(self) -> None:
        task_ops.close(self.root, "job1", check_todo=False)  # closed before the folder is set
        self.new(name="gone", kind="qa")
        task_ops.close(self.root, "gone", check_todo=False)
        self.new(name="kept", kind="qa")
        task_ops.close(self.root, "kept", check_todo=False)
        taskarchive.archive(self.root, ["gone", "kept"], to=str(self.shelf), apply=True, keep=True)
        index = json.loads((self.shelf / "archive.json").read_text(encoding="utf-8"))
        index["tasks"][0]["archived_at"] = "2001-01-01T00:00:00+00:00"  # its detail is gone by the clock
        (self.shelf / "archive.json").write_text(json.dumps(index), encoding="utf-8")
        self.use_team()
        taskpublish.sweep(self.root, archived=True)
        self.assertEqual(sorted(row["task"] for row in self.rows()), ["job1", "kept"])
        self.assertTrue(self.card("kept")["archived_at"])
        before = self.published()
        with mock.patch("modules.task.taskexport.export") as again:
            taskpublish.sweep(self.root, archived=True)
        again.assert_not_called()
        self.assertEqual(self.published(), before)
        other = self.team.parent / "other"
        other.mkdir()
        self.use_team(other)
        taskpublish.sweep(self.root, archived=True)
        self.assertEqual(sorted(path.name for path in (other / self.own().name).iterdir()), ["index.json", "job1", "kept"])

    def test_clearing_the_setting_leaves_the_files(self) -> None:
        self.use_team()
        task_ops.close(self.root, "job1", check_todo=False)
        before = self.published()
        teamfolder.remember(self.root, "")
        taskpublish.sweep(self.root, archived=True)
        taskpublish.clean(self.root, now=time.time() + 999 * 86400)
        self.assertEqual(self.published(), before)

    def test_two_processes_at_once_lose_no_index_row(self) -> None:
        names = [f"task{number}" for number in range(8)]
        for name in names:
            self.new(name=name, kind="qa")
            task_ops.close(self.root, name, check_todo=False)
        self.use_team()
        script = "import sys; from pathlib import Path; from modules.task import taskpublish\nfor name in sys.argv[2:]: taskpublish.publish(Path(sys.argv[1]), '.workspace/sandbox/tasks/' + name)"
        env = {**self.env, "PYTHONPATH": str(ENGINE)}
        running = [subprocess.Popen([sys.executable, "-c", script, str(self.root), *part], env=env) for part in (names[::2], names[1::2])]
        for process in running:
            self.assertEqual(process.wait(60), 0)
        self.assertEqual(sorted(row["task"] for row in self.rows()), names)


class CleanTests(TeamCase):
    def setUp(self) -> None:
        super().setUp()
        self.use_team()
        _person, _code, folder = teamfolder.identity(self.root)
        self.mine = self.team / folder

    def put(self, name: str, days_ago: float, own=None, card_name: str = "") -> None:
        folder = (own or self.mine) / name
        (folder / "files").mkdir(parents=True)
        (folder / "dev" / "r").mkdir(parents=True)
        (folder / "files" / "TASK.md").write_text("t", encoding="utf-8")
        (folder / "dev" / "r" / "a.sql").write_text("a", encoding="utf-8")
        (folder / "chat.jsonl").write_text("{}\n", encoding="utf-8")
        at = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(self.now - days_ago * 86400))
        teamfolder.write_json(folder / "card.json", {"task": card_name or name, "archived_at": at, "detail": True})

    def index(self, own, *names: str) -> None:
        rows = []
        for name in names:
            card = json.loads((own / name / "card.json").read_text(encoding="utf-8")) if (own / name / "card.json").is_file() else {"archived_at": "2001-01-01T00:00:00+00:00"}
            rows.append({"task": name, "archived_at": card["archived_at"], "detail": True})
        teamfolder.write_json(own / "index.json", {"v": 1, "tasks": rows})

    def detail(self, folder) -> bool:
        return (folder / "files").is_dir() and (folder / "dev").is_dir() and (folder / "chat.jsonl").is_file()

    def test_only_the_due_one_of_ones_own_is_cleaned(self) -> None:
        self.now = time.time()
        self.put("due", 31)
        self.put("young", 29)
        self.put("other-name", 31, card_name="someone-else")
        other = self.team / "Jo-0000"
        self.put("theirs", 99, own=other)
        self.index(other, "theirs")
        outside = self.team / "outside"
        self.put("outside", 99, own=self.team)
        names = ["due", "young", "other-name", "../outside"]
        self.put("linked-inside", 31)
        self.put("linked", 31, own=self.team / "elsewhere")
        try:
            os.symlink(outside, self.mine / "linked-inside" / "dev" / "r" / "far")
            os.symlink(self.team / "elsewhere" / "linked", self.mine / "linked")
            names += ["linked-inside", "linked"]
        except (OSError, NotImplementedError):
            pass
        self.index(self.mine, *names)
        rows = json.loads((self.mine / "index.json").read_text(encoding="utf-8"))["tasks"]
        rows.append({"task": "..", "archived_at": "2001-01-01T00:00:00+00:00", "detail": True})
        teamfolder.write_json(self.mine / "index.json", {"v": 1, "tasks": rows})
        taskpublish.clean(self.root, now=self.now)
        self.assertEqual(sorted(path.name for path in (self.mine / "due").iterdir()), ["card.json"])
        self.assertFalse(json.loads((self.mine / "due" / "card.json").read_text(encoding="utf-8"))["detail"])
        self.assertEqual({row["task"]: row["detail"] for row in self.rows()}["due"], False)
        self.assertEqual(sum(row["detail"] for row in self.rows()), len(rows) - 1)
        for folder in (self.mine / "young", self.mine / "other-name", other / "theirs", outside, self.team / "elsewhere" / "linked", self.mine / "linked-inside"):
            self.assertTrue(self.detail(folder), str(folder))
        self.assertEqual(teamfolder.read_state(self.root)["error"], "")

    def test_keep_days_zero_keeps_everything(self) -> None:
        self.now = time.time()
        self.put("due", 999)
        self.index(self.mine, "due")
        (self.root / ".harness" / "policies" / "task.override.json").write_text(json.dumps({"transcript": {"keep_days": 0}}), encoding="utf-8")
        taskpublish.clean(self.root)
        self.assertTrue(self.detail(self.mine / "due"))


class BoardTests(test_boardserve.ServeCase):
    """A board that runs: the hub tells the publisher."""

    def setUp(self) -> None:
        quick = mock.patch.object(taskpublish, "PACE_S", 0.05)
        quick.start()
        self.addCleanup(quick.stop)
        super().setUp()
        holder = self.root.parent / (self.root.name + "-team")
        holder.mkdir()
        self.addCleanup(shutil.rmtree, holder, True)
        self.team = holder.resolve()
        (self.root / ".harness" / "policies" / "user.override.json").write_text(json.dumps({"name": "Alex"}), encoding="utf-8")

    def turn_ends(self) -> None:
        self.prompt("go on")
        self.hook(payload("Stop", SESSION))

    def card(self, name: str = "job1"):
        own = self.team / teamfolder.read_state(self.root)["folder"]
        return json.loads((own / name / "card.json").read_text(encoding="utf-8"))

    def test_the_setting_starts_and_stops_it_and_each_moment_is_published(self) -> None:
        cookie = self.pair()
        self.assertEqual(publisher_threads(), [])
        status, answer, _headers = self.request("POST", "/api/storage", {"do": "team", "folder": "relative/path"}, cookie=cookie)
        self.assertEqual(status, 409, answer)
        status, _answer, _headers = self.request("POST", "/api/storage", {"do": "team", "folder": str(self.team)})
        self.assertEqual(status, 403)
        status, answer, _headers = self.request("POST", "/api/storage", {"do": "team", "folder": str(self.team)}, cookie=cookie)
        self.assertEqual((status, answer["result"]["team"]["path"], answer["result"]["team"]["state"][0]), (200, str(self.team), "working"))
        self.assertEqual(len(publisher_threads()), 1)
        self.assertTrue(until(lambda: self.card()["status"] == "open"), "the catch-up")
        self.agent_at_work()
        self.assertTrue(until(lambda: self.card()["state"] != "waiting"), "a state change")
        self.turn_ends()
        self.served_boards[0].hub.touch("job1")  # what the judging service does after the Stop
        self.assertTrue(until(lambda: self.card()["state"] == "waiting"), "the end of a turn")
        task_ops.close(self.root, "job1", check_todo=False)
        self.assertTrue(until(lambda: self.card()["status"] == "closed"), "close")
        taskarchive.archive(self.root, ["job1"], to=str(self.root.parent / (self.root.name + "-team") / "shelf"), apply=True)
        self.assertTrue(self.card()["archived_at"], "archive publishes by itself")
        status, answer, _headers = self.request("POST", "/api/storage", {"do": "team", "folder": ""}, cookie=cookie)
        self.assertEqual((status, answer["result"]["team"]["path"]), (200, ""))
        self.assertTrue(until(lambda: not publisher_threads()))
        self.assertTrue(self.card())

    def test_the_thread_ends_with_the_board(self) -> None:
        teamfolder.remember(self.root, str(self.team))
        board = self.served_boards[0]
        board.publisher.sync()
        self.assertTrue(publisher_threads())
        self.stop()
        self.assertTrue(until(lambda: not publisher_threads()))


if __name__ == "__main__":
    unittest.main()
