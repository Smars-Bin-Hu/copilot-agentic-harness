"""1.8.9: the Scripts tab of the task page: `desk["scripts"]` lists DEV/_manual/ (with new/changed marks) and the check scripts of TEST/, never the records of a test run."""

from __future__ import annotations

import json
import os
import unittest
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

import support  # noqa: F401  (puts the engine on sys.path)
from core import calls, filecache, tasks
from modules.task import callrecord, evidence, taskdesk, taskfiles, taskparts, taskreview, tasksnap, task as task_ops
from taskcase import NAME, TASK, TaskCase


class ScriptsTests(TaskCase):
    def setUp(self) -> None:
        super().setUp()
        self.new()
        self.write_plan()

    def put(self, relative: str, text: str = "select 1;\n") -> None:
        path = self.task / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def scripts(self):
        return taskdesk.desk(self.root, NAME)["scripts"]

    def test_nothing_gives_none(self) -> None:
        self.assertIsNone(self.scripts())
        self.put("DEV/repo/a.sql")  # a file for a repository is not a script
        self.put("TEST/results-DEV.md", "ok")
        self.assertIsNone(self.scripts())

    def test_dev_manual_files_are_listed_with_marks(self) -> None:
        self.put("DEV/_manual/b.sql")
        self.put("DEV/_manual/sub/a.sql")
        got = self.scripts()
        self.assertEqual([item["path"] for item in got["dev"]], ["DEV/_manual/b.sql", "DEV/_manual/sub/a.sql"])
        self.assertEqual(got["dev"][0]["size"], len("select 1;\n"))
        self.assertEqual(got["test"], [])
        self.assertTrue(all(item["mark"] in ("new", "changed", "") for item in got["dev"]))

    def test_marks_come_from_the_changes_data(self) -> None:
        files = [{"path": "DEV/_manual/n.sql", "size": 1, "kind": "text"}, {"path": "DEV/_manual/m.sql", "size": 2, "kind": "text"}, {"path": "DEV/_manual/u.sql", "size": 3, "kind": "text"}]
        view = {"files": [{"path": "_manual/n.sql", "action": "create"}, {"path": "_manual/m.sql", "action": "modify"}], "unchanged_files": ["_manual/u.sql"]}
        got = taskdesk.scripts(files, view)
        self.assertEqual([item["mark"] for item in got["dev"]], ["new", "changed", ""])

    def test_test_records_are_left_out(self) -> None:
        for name in ("results-DEV.md", "summary.md", "defects.md", "steps-DEV.md", "given.txt", "ran.txt", "evidence/x.png", "runs/r1/out.txt", "Results-IST.md"):
            self.put("TEST/" + name, "x")
        self.put("TEST/a.sql")
        self.put("TEST/sub/b.sql")
        self.put("TEST/sub/summary.md", "kept: only the top records are left out")
        self.put("TEST/.hidden.sql")
        self.put("DEV/_manual/.hid.sql")
        got = self.scripts()
        self.assertEqual([item["path"] for item in got["test"]], ["TEST/a.sql", "TEST/sub/b.sql", "TEST/sub/summary.md"])
        self.assertEqual(got["dev"], [])
        self.assertEqual(set(got["test"][0]), {"path", "size"})


def old_scripts(root: Path, task: str, data: Dict[str, Any]) -> Any:
    """The Scripts part as it was built before 1.9 step 47: the whole listing, the whole diff of DEV/, every call and every saved run."""
    listed = taskfiles.listing(root, task)
    call_rows = callrecord.listing(root, task, evidence.listing(root, task))
    changes_view = taskdesk.changed(root, task, data)
    return taskdesk.scripts(listed, changes_view, taskdesk.server_runs(call_rows, [item["path"] for item in listed if item["path"].startswith(tasks.DEV_NAME + "/") and tasks.is_manual(item["path"].split("/", 1)[-1])]))


def same(value: Any) -> str:
    return json.dumps(value, sort_keys=True, default=str)


def file_checks(build: Any) -> int:
    """How many file checks (stat, lstat, scandir, is_file, is_dir, is_symlink, exists, a read) `build()` makes."""
    counts: Dict[str, int] = {}

    def counting(name: str, original: Any) -> Any:
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            counts[name] = counts.get(name, 0) + 1
            return original(*args, **kwargs)
        return wrapper

    with mock.patch.object(os, "stat", counting("stat", os.stat)), mock.patch.object(os, "lstat", counting("lstat", os.lstat)), mock.patch.object(os, "scandir", counting("scandir", os.scandir)), \
            mock.patch.object(Path, "stat", counting("pstat", Path.stat)), mock.patch.object(Path, "is_file", counting("is_file", Path.is_file)), mock.patch.object(Path, "is_dir", counting("is_dir", Path.is_dir)), \
            mock.patch.object(Path, "is_symlink", counting("is_symlink", Path.is_symlink)), mock.patch.object(Path, "read_bytes", counting("read", Path.read_bytes)), \
            mock.patch.object(Path, "read_text", counting("read_text", Path.read_text)), mock.patch.object(Path, "exists", counting("exists", Path.exists)):
        build()
    return sum(counts.values())


class Kept:
    """A pass of the board that keeps its walks, as `Board.part_value` makes it."""

    def __enter__(self) -> "Kept":
        filecache.keep(30.0)
        self.pass_ = filecache.one_pass()
        self.pass_.__enter__()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.pass_.__exit__(*exc)
        filecache.keep(0)


class ScriptsPartTests(TaskCase):
    """`taskdesk.scripts_view` gives what the whole-listing, whole-diff build gave, on a task with scripts new, changed, unchanged and deleted, with and without the board's kept walks."""

    def setUp(self) -> None:
        super().setUp()
        self.new()
        self.write_plan()
        self.addCleanup(filecache.keep, 0)
        callrecord.forget()

    def put(self, relative: str, text: Any = "select 1;\n") -> Path:
        path = self.task / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
        return path

    def fetched(self, key: str, base_text: str) -> None:
        """A script of DEV/ taken in by hand: its fetched copy is `base_text`."""
        base = tasks.base_dir(self.root, TASK) / key
        base.parent.mkdir(parents=True, exist_ok=True)
        base.write_text(base_text, encoding="utf-8")
        with task_ops.locked(self.root, TASK) as data:
            data.setdefault("manual_files", {})[key] = {"from": "x", "sha256": "0"}

    def call(self, seconds: int, command: str, how: str = "plan") -> None:
        line = {"at": "2026-01-05T10:00:%02d+00:00" % seconds, "command": command, "system": "db", "env": "dev", "verb": "write", "how": how}
        path = calls.path(self.root, TASK)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line) + "\n")
        callrecord.forget()

    def saved(self, number: int, command: str, by: str = "agent", seconds: int = 30) -> None:
        path = self.task / "RUNS" / "dev" / "results.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        text = path.read_text(encoding="utf-8") if path.exists() else "# Results\n"
        text += f"\n## Run {number} (E{number})\n\n<!-- evidence E{number} by {by} at 2026-01-05T10:00:{seconds:02d}+00:00 env dev -->\n\n### What was run\n\n```text\n{command}\n```\n\n### As the agent saved them\n\n```text\nok\n```\n"
        path.write_text(text, encoding="utf-8")

    def stage(self) -> None:
        self.approve_plan()
        self.fetch("repo_b/src/a.sql")
        self.dev("repo_b/src/a.sql", "select 1, 2;\n")
        for number in range(40):  # a big task: many files of a repository
            self.dev(f"repo_b/src/gen/f{number}.sql", f"select {number};\n")
        self.put("DEV/_server/new.sql")
        self.put("DEV/_server/sub/deep.sql")
        self.put("DEV/_server/same.sql", "select 5;\n")
        self.fetched("_server/same.sql", "select 5;\n")
        self.put("DEV/_server/changed.sql", "select 6;\n")
        self.fetched("_server/changed.sql", "select 1;\n")
        self.put("DEV/_server/crlf.sql", "a\r\nb\r\n")
        self.fetched("_server/crlf.sql", "a\nb\n")
        self.put("DEV/_server/bin.dat", b"\xff\x00\x01")
        self.put("DEV/_server/binfetched.dat", b"\xff\x00\x02")
        self.fetched("_server/binfetched.dat", "text\n")
        self.put("DEV/_server/gone.sql", "select 7;\n")
        self.fetched("_server/gone.sql", "select 7;\n")
        self.put("DEV/_server/.hidden.sql")
        self.put("DEV/_server/__pycache__/x.pyc", "x")
        (self.task / "DEV" / "_server" / "emptydir").mkdir()
        self.put("DEV/_manual/old.sql")
        self.put("TEST/check.sql")
        self.put("TEST/results-DEV.md", "ok")
        self.put("TEST/sub/probe.sql")
        with task_ops.locked(self.root, TASK) as data:
            data["deletes"] = ["_server/gone.sql", "repo_b/src/b.sql"]
        self.call(10, "psql -f new.sql")
        self.call(20, "psql -f changed.sql")
        self.call(25, "cat deep.sql", how="read")
        self.call(26, "echo nothing named")
        self.call(27, "psql -f a.sql")  # a file of a repository is not a script
        self.saved(1, "psql -f new.sql")
        self.saved(2, "psql -f changed.sql", seconds=40)
        self.saved(3, "other thing", by="person")

    def both(self) -> None:
        data = tasks.read(self.root, TASK)
        want = old_scripts(self.root, TASK, data)
        self.assertEqual(same(taskdesk.scripts_view(self.root, TASK, data)), same(want))
        with Kept():
            self.assertEqual(same(taskdesk.scripts_view(self.root, TASK, data)), same(old_scripts(self.root, TASK, data)))
            self.assertEqual(same(taskdesk.scripts_view(self.root, TASK, data)), same(want))
        return want

    def test_a_task_with_scripts_new_changed_unchanged_and_deleted(self) -> None:
        self.stage()
        want = self.both()
        marks = {item["path"]: item["mark"] for item in want["dev"]}
        self.assertEqual(marks["DEV/_server/new.sql"], "new")
        self.assertEqual(marks["DEV/_server/changed.sql"], "changed")
        self.assertEqual(marks["DEV/_server/same.sql"], "")
        self.assertEqual(marks["DEV/_server/crlf.sql"], "changed")
        self.assertEqual(marks["DEV/_server/bin.dat"], "new")
        self.assertEqual(marks["DEV/_server/binfetched.dat"], "changed")
        self.assertEqual(marks["DEV/_server/gone.sql"], "")
        self.assertEqual(marks["DEV/_manual/old.sql"], "new")
        runs = {item["path"]: item["runs"] for item in want["dev"]}
        self.assertEqual(len(runs["DEV/_server/new.sql"]), 1)
        self.assertEqual(runs["DEV/_server/new.sql"][0]["evidence"], ["E1"])
        self.assertEqual(runs["DEV/_server/changed.sql"][0]["evidence"], ["E2"])
        self.assertEqual([item["path"] for item in want["test"]], ["TEST/check.sql", "TEST/sub/probe.sql"])

    def test_the_build_does_not_make_the_whole_diff_or_read_what_the_tab_does_not_use(self) -> None:
        self.stage()
        data = tasks.read(self.root, TASK)
        boom = AssertionError("not needed for the Scripts part")
        read: List[str] = []
        original = Path.read_bytes

        def spy(path: Path) -> bytes:
            read.append(path.as_posix())
            return original(path)

        with mock.patch.object(taskdesk, "changed", side_effect=boom), mock.patch.object(task_ops, "changes", side_effect=boom), mock.patch.object(taskfiles, "listing", side_effect=boom), \
                mock.patch.object(Path, "read_bytes", spy), mock.patch.object(evidence, "section_parts", wraps=evidence.section_parts) as parsed:
            taskdesk.scripts_view(self.root, TASK, data)
        self.assertFalse([name for name in read if "/DEV/repo_b/" in name], read)
        self.assertTrue(parsed.called)

    def test_a_task_with_no_scripts_reads_no_call_and_no_saved_run(self) -> None:
        self.approve_plan()
        self.dev("repo_b/src/a.sql", "select 1, 2;\n")
        self.put("TEST/check.sql")
        self.call(10, "psql -f a.sql")
        self.saved(1, "psql -f a.sql")
        data = tasks.read(self.root, TASK)
        self.assertEqual(same(taskdesk.scripts_view(self.root, TASK, data)), same(old_scripts(self.root, TASK, data)))
        with mock.patch.object(callrecord, "_paired", side_effect=AssertionError("calls")), mock.patch.object(evidence, "listing", side_effect=AssertionError("runs")), \
                mock.patch.object(task_ops, "manual_changes", side_effect=AssertionError("marks")):
            got = taskdesk.scripts_view(self.root, TASK, data)
        self.assertEqual([item["path"] for item in got["test"]], ["TEST/check.sql"])

    def test_scripts_with_no_call_load_no_saved_run_and_the_runs_are_the_same(self) -> None:
        self.put("DEV/_server/a.sql")
        self.saved(1, "psql -f a.sql")
        data = tasks.read(self.root, TASK)
        self.assertEqual(same(taskdesk.scripts_view(self.root, TASK, data)), same(old_scripts(self.root, TASK, data)))
        with mock.patch.object(evidence, "listing", side_effect=AssertionError("runs")):
            taskdesk.scripts_view(self.root, TASK, data)
        self.call(10, "psql -f a.sql")
        self.assertEqual(taskdesk.scripts_view(self.root, TASK, data)["dev"][0]["runs"][0]["evidence"], ["E1"])
        self.assertEqual(same(taskdesk.scripts_view(self.root, TASK, data)), same(old_scripts(self.root, TASK, data)))

    def test_no_base_no_server_folder_and_a_task_with_no_dev(self) -> None:
        data = tasks.read(self.root, TASK)
        self.assertEqual(same(taskdesk.scripts_view(self.root, TASK, data)), same(old_scripts(self.root, TASK, data)))
        self.assertIsNone(taskdesk.scripts_view(self.root, TASK, data))
        self.put("DEV/_server/a.sql")  # no base folder at all, nothing fetched
        self.assertEqual(taskdesk.scripts_view(self.root, TASK, tasks.read(self.root, TASK))["dev"][0]["mark"], "new")
        self.both()
        broken = dict(tasks.read(self.root, TASK))
        del broken["deletes"]  # a task record that `changes` cannot use: no marks, as the page's Changes data gives
        self.assertEqual(same(taskdesk.scripts_view(self.root, TASK, broken)), same(old_scripts(self.root, TASK, broken)))

    def test_the_cut_of_the_listing_is_the_same(self) -> None:
        self.stage()
        for limit in (3, 5, 9, 12, 20, 60):
            with mock.patch.object(taskfiles, "MAX_LISTED", limit):
                data = tasks.read(self.root, TASK)
                self.assertEqual(same(taskdesk.scripts_view(self.root, TASK, data)), same(old_scripts(self.root, TASK, data)), limit)

    def test_the_checks_of_files_are_counted_on_a_task_of_many_files(self) -> None:
        self.stage()
        for number in range(300):
            self.dev(f"repo_b/src/big/d{number % 7}/f{number}.sql", f"select {number};\n")
        data = tasks.read(self.root, TASK)
        before = file_checks(lambda: old_scripts(self.root, TASK, data))
        after = file_checks(lambda: taskdesk.scripts_view(self.root, TASK, data))
        print("scripts part file checks on 340 DEV files: before %d, after %d" % (before, after))
        self.assertLess(after * 5, before)
        with Kept():
            before_kept = file_checks(lambda: old_scripts(self.root, TASK, data))
        with Kept():
            after_kept = file_checks(lambda: taskdesk.scripts_view(self.root, TASK, data))
        print("  in the board's pass: before %d, after %d" % (before_kept, after_kept))
        self.assertLess(after_kept * 3, before_kept)


class ListingTests(TaskCase):
    """`taskfiles.listing` read from the directory entries (the board's pass) gives the list the walk by `rglob` gives, and `script_listing` the items of it the tab uses."""

    def setUp(self) -> None:
        super().setUp()
        self.new()
        self.addCleanup(filecache.keep, 0)

    def put(self, relative: str, text: str = "x\n") -> None:
        path = self.task / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def stage(self) -> None:
        for name in ("REQ/a.md", "REQ/originals/o.pdf", "REQ/o.convert.md", "REQ/Zed.txt", "REQ/sub/Beta.md", "REQ/sub/alpha.md", "REF/r.sql", "INBOX/i.txt", "DEV/_server/s.sql", "DEV/repo/x/y.py", "DEV/repo/X.py",
                     "DEV/.git/config", "DEV/repo/__pycache__/m.pyc", "DEV/repo/.hid/z", "RUNS/r1/results.md", "TEST/t.sql", "TEST/results-DEV.md", "OTHER/o.md", "Zebra/z.md", "READ/code.py", "top.md", ".hiddentop/h", "SNAPSHOT/s", "DEV_r1/f.sql", "DEV_r1/sub/g.sql"):
            self.put(name)
        (self.task / "REQ" / "o.convert.md").write_text("# c\n\n## Files\n\n- `a.md`\n- `gone.md`\n", encoding="utf-8")
        for name in ("REQ/empty", "DEV/emptyd", "TEST/e1/e2", "OTHER/onlyhidden", "Void", "DEV_r1/ed"):
            (self.task / name).mkdir(parents=True, exist_ok=True)
        (self.task / "OTHER" / "onlyhidden" / ".h").write_text("x", encoding="utf-8")
        try:
            (self.task / "REF" / "link.sql").symlink_to(self.task / "REF" / "r.sql")
            (self.task / "REF" / "linkdir").symlink_to(self.task / "DEV", target_is_directory=True)
            (self.task / "toplink").symlink_to(self.task / "DEV", target_is_directory=True)
            (self.task / "REF" / "broken").symlink_to(self.task / "nowhere")
        except (OSError, NotImplementedError):
            pass

    def test_both_walks_give_the_same_list(self) -> None:
        self.stage()
        for folders in (None, ("DEV_r1",), ("DEV",), ("DEV", "REQ")):
            for limit in (800, 4, 8, 13, 22):
                with mock.patch.object(taskfiles, "MAX_LISTED", limit):
                    plain = taskfiles.listing(self.root, TASK, folders)
                    with Kept():
                        kept = taskfiles.listing(self.root, TASK, folders)
                    self.assertEqual(kept, plain, (folders, limit))
        self.assertIn({"path": "REQ/empty", "size": 0, "kind": "folder"}, taskfiles.listing(self.root, TASK))

    def test_the_script_listing_is_the_part_of_the_list_the_tab_uses(self) -> None:
        self.stage()
        for limit in (800, 5, 9, 14, 20):
            with mock.patch.object(taskfiles, "MAX_LISTED", limit):
                full = taskfiles.listing(self.root, TASK)
                want = [item for item in full if item["kind"] != "folder" and ((item["path"].startswith("DEV/") and tasks.is_manual(item["path"].split("/", 1)[1])) or item["path"].startswith("TEST/"))]
                self.assertEqual(taskfiles.script_listing(self.root, TASK), want, limit)
                self.assertEqual(taskdesk.scripts(taskfiles.script_listing(self.root, TASK), {"files": []}), taskdesk.scripts(full, {"files": []}), limit)

    def test_an_unreadable_task_folder_gives_nothing(self) -> None:
        self.assertEqual(taskfiles.script_listing(self.root, "tasks/nothing"), [])
        with Kept():
            self.assertEqual(taskfiles.listing(self.root, "tasks/nothing"), [])


class RoundsPartTests(TaskCase):
    """The rounds part gives what `past_rounds` made from the whole review; it walks the task folder only when what it shows depends on the files of now."""

    def setUp(self) -> None:
        super().setUp()
        self.new()
        self.write_plan()
        self.addCleanup(filecache.keep, 0)

    def reopen(self, **patch: Any) -> Dict[str, Any]:
        with task_ops.locked(self.root, TASK) as data:
            data["rounds"] = [{"round": 1, "started_at": "t", "plan": {}, "promote": {"state": "done", "branch": "b"}, "branch": "b1", "dev": "", "diff_file": "", "plan_file": "", "files": ["a"], "deletes": []}]
            data["round"] = 2
            data["events"] = [{"at": "", "round": 1, "what": "review", "detail": "n=1"}]
            for key, value in patch.items():
                data[key] = value
        return tasks.read(self.root, TASK)

    def old(self, data: Dict[str, Any]) -> Any:
        return taskdesk.past_rounds(self.root, TASK, data, taskdesk.reviews(self.root, TASK, data), taskdesk.history(data))

    def check(self, walks: bool) -> None:
        data = tasks.read(self.root, TASK)
        want = same(self.old(data))
        for kept in (False, True):
            digest = mock.patch.object(tasksnap, "listing", wraps=tasksnap.listing)
            with digest as listed:
                if kept:
                    with Kept():
                        got = same(taskparts.part_value(self.root, NAME, "rounds")["rounds"])
                else:
                    got = same(taskparts.part_value(self.root, NAME, "rounds")["rounds"])
            self.assertEqual(got, want)
            self.assertEqual(bool(listed.called), walks, kept)

    def test_a_task_never_opened_again_has_no_rounds_and_builds_no_review(self) -> None:
        with mock.patch.object(taskdesk, "reviews", side_effect=AssertionError("review")), mock.patch.object(taskdesk, "history", side_effect=AssertionError("history")):
            self.assertEqual(taskparts.part_value(self.root, NAME, "rounds"), {"rounds": []})
        self.assertEqual(self.old(tasks.read(self.root, TASK)), [])

    def test_an_open_task_with_an_earlier_round_and_no_passed_check_is_not_walked(self) -> None:
        self.put_files()
        self.reopen()
        self.check(walks=False)

    def put_files(self) -> None:
        for number in range(20):
            (self.task / "DEV" / "repo").mkdir(parents=True, exist_ok=True)
            (self.task / "DEV" / "repo" / f"f{number}.sql").write_text("x", encoding="utf-8")

    def checks(self, verdicts: List[str], digest: str, round_: int = 2) -> None:
        with task_ops.locked(self.root, TASK) as data:
            review = taskreview.state_of(data)
            review["n"] = 1
            review["rounds"] = [{"number": 1, "task_round": 1, "ordinal": 1, "verdict": "PASS", "digest": "old", "started_at": "2026-10-20T01:00:00+00:00"}]
            review["rounds"] += [{"number": index + 2, "task_round": round_, "ordinal": index + 1, "verdict": verdict, "digest": digest, "started_at": "2026-10-20T02:00:00+00:00"} for index, verdict in enumerate(verdicts)]

    def test_a_failed_or_pending_last_check_is_not_walked_and_the_same(self) -> None:
        self.put_files()
        self.reopen()
        self.checks(["FAIL"], "d1")
        self.check(walks=False)
        self.checks(["PASS", "FAIL"], "d1")
        self.check(walks=False)
        self.checks(["FAIL", ""], "d1")  # a check that has not answered yet is not one that counts
        self.check(walks=False)

    def test_a_passed_check_that_the_files_moved_past_walks_and_shows_what_changed(self) -> None:
        self.put_files()
        self.reopen()
        self.checks(["PASS"], tasksnap.results_digest(self.root, TASK))
        self.check(walks=True)
        (self.task / "DEV" / "repo" / "f1.sql").write_text("changed", encoding="utf-8")
        self.check(walks=True)

    def test_a_settled_task_is_not_walked_and_checks_after_the_close_are(self) -> None:
        self.put_files()
        self.reopen(status="closed")
        self.checks(["PASS"], "d1")
        self.check(walks=False)
        with task_ops.locked(self.root, TASK) as data:
            taskreview.state_of(data)["after"] = {"n": 1, "by": "x", "at": "t", "session": "s"}
        self.check(walks=True)
        self.assertTrue(taskdesk.past_needs_walk(tasks.read(self.root, TASK)))

    def test_the_checks_of_files_are_counted_on_a_task_of_many_files(self) -> None:
        for number in range(340):
            (self.task / "DEV" / "repo" / f"d{number % 9}").mkdir(parents=True, exist_ok=True)
            (self.task / "DEV" / "repo" / f"d{number % 9}" / f"f{number}.sql").write_text("x", encoding="utf-8")
        data = self.reopen()
        before = file_checks(lambda: self.old(data))
        after = file_checks(lambda: taskparts.part_value(self.root, NAME, "rounds"))
        print("rounds part file checks on 340 DEV files: before %d, after %d" % (before, after))
        self.assertEqual(same(taskparts.part_value(self.root, NAME, "rounds")["rounds"]), same(self.old(data)))
        self.assertLess(after * 3, before)
        with Kept(), mock.patch.object(filecache, "walk_files", wraps=filecache.walk_files) as walked:  # the board's own pass: the walk of the folder is by directory entries (one stat a file)
            self.old(data)
            self.assertEqual(walked.call_count, 1)
        with Kept(), mock.patch.object(filecache, "walk_files", wraps=filecache.walk_files) as walked:
            taskparts.part_value(self.root, NAME, "rounds")
            self.assertEqual(walked.call_count, 0)

    def test_a_record_of_the_present_round_among_the_earlier_ones_is_walked(self) -> None:
        self.put_files()
        data = self.reopen()
        self.assertFalse(taskdesk.past_needs_walk(data))
        data["rounds"][0]["round"] = data["round"]
        self.assertTrue(taskdesk.past_needs_walk(data))
        self.assertTrue(taskdesk.past_needs_walk({"rounds": [{"round": 1}], "review": {"rounds": [{"task_round": 1}]}}))  # a record that cannot be read: yes


if __name__ == "__main__":
    unittest.main()
