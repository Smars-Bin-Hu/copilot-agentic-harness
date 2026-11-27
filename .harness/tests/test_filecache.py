"""1.8.25: the board server reads a file again only when it changed, and a task page reads the tools policy once and one task's row, not every task's."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import List

import support  # noqa: F401  (puts the engine on sys.path)
from core import config, filecache, state, tasks
from modules.task import taskdesk, tasklife
from taskcase import NAME, TASK, TaskCase

OPENS: List[str] = []
sys.addaudithook(lambda event, args: OPENS.append(str(args[0])) if event == "open" and args[1] is not None and isinstance(args[0], (str, os.PathLike)) else None)  # Python 3.9 tells one open twice: the second with no mode


def opened(path: Path) -> int:
    return sum(1 for item in OPENS if item == str(path))


class SnapListingTests(unittest.TestCase):
    """1.9: the result files of a task are walked once in a drawing of the board, not once per asker (row, ribbon, Review tab)."""

    def setUp(self) -> None:
        from modules.task import tasksnap

        self.snap = tasksnap
        self.walks: List[str] = []
        self.real = tasksnap.result_files
        self.folder = Path(tempfile.mkdtemp())
        (self.folder / "a.md").write_text("a", encoding="utf-8")
        tasksnap.result_files = lambda root, task: (self.walks.append(task), [("a.md", self.folder / "a.md")])[1]  # type: ignore[assignment]
        filecache.enable()

    def tearDown(self) -> None:
        self.snap.result_files = self.real  # type: ignore[assignment]
        filecache.enable(False)

    def test_one_walk_in_a_pass_and_each_caller_gets_its_own_copy(self) -> None:
        with filecache.one_pass():
            first = self.snap.listing(self.folder, "t")
            first[0]["path"] = "changed by a caller"
            first.append({"path": "added by a caller"})
            second = self.snap.listing(self.folder, "t")
            self.snap.results_digest(self.folder, "t")
            self.snap.listing(self.folder, "other")
        self.assertEqual(self.walks, ["t", "other"])
        self.assertEqual([item["path"] for item in second], ["a.md"])

    def test_the_files_and_their_digests_share_one_walk_in_a_pass(self) -> None:
        self.snap.result_files = self.real  # type: ignore[assignment]
        real_found, walks = self.snap.found_files, []
        self.snap.found_files = lambda root, task: (walks.append(task), [("a.md", self.folder / "a.md")])[1]  # type: ignore[assignment]
        try:
            with filecache.one_pass():
                files = self.snap.result_files(self.folder, "t")
                files.append(("added by a caller", self.folder))
                self.assertEqual([item["path"] for item in self.snap.listing(self.folder, "t")], ["a.md"])
                self.assertEqual(len(self.snap.result_files(self.folder, "t")), 1)
            self.assertEqual(walks, ["t"])
            self.snap.result_files(self.folder, "t")
            self.assertEqual(walks, ["t", "t"])
        finally:
            self.snap.found_files = real_found  # type: ignore[assignment]

    def test_outside_a_pass_and_in_the_next_pass_the_folder_is_walked_again(self) -> None:
        self.snap.listing(self.folder, "t")
        self.snap.listing(self.folder, "t")
        self.assertEqual(self.walks, ["t", "t"])
        with filecache.one_pass():
            self.snap.listing(self.folder, "t")
        with filecache.one_pass():
            self.snap.listing(self.folder, "t")
        self.assertEqual(len(self.walks), 4)

    def test_a_write_by_this_process_in_the_pass_makes_the_next_asker_walk_again(self) -> None:
        with filecache.one_pass():
            self.snap.listing(self.folder, "t")
            state.atomic_write(self.folder / "b.json", {})
            self.snap.listing(self.folder, "t")
        self.assertEqual(self.walks, ["t", "t"])


class HeldTests(unittest.TestCase):
    """1.9, hub core: what `held` made serves the board's later drawings for a short time, and is dropped when the task is said to have changed."""

    def setUp(self) -> None:
        filecache.enable()
        self.made: List[int] = []
        self.addCleanup(filecache.enable, False)
        self.addCleanup(filecache.keep, 0)

    def make(self) -> int:
        self.made.append(1)
        return len(self.made)

    def ask(self, key: str = "snap\0/root\0tasks/one") -> int:
        with filecache.one_pass():
            return filecache.held(key, self.make)

    def test_off_by_default_it_is_one_value_per_pass(self) -> None:
        self.assertEqual([self.ask(), self.ask()], [1, 2])

    def test_kept_across_passes_while_the_time_runs_and_made_again_after(self) -> None:
        filecache.keep(30)
        self.assertEqual([self.ask(), self.ask()], [1, 1])
        filecache.keep(0.01)
        time.sleep(0.03)
        self.assertEqual(self.ask(), 2)

    def test_a_value_made_while_the_task_was_said_to_have_changed_is_not_kept(self) -> None:
        # the walk began before the change; the "changed" came while it ran and found nothing to drop: the old walk must not serve the next drawing
        filecache.keep(30)
        for drop in (lambda: filecache.unhold("one"), lambda: filecache.unhold(), lambda: filecache.forget("/root/tasks/one/x.md")):
            del self.made[:]

            def slow() -> int:
                drop()
                return self.make()

            with filecache.one_pass():
                self.assertEqual(filecache.held("snap\0/root\0tasks/one", slow), 1)
            self.assertEqual(self.ask(), 2)  # made again
            self.assertEqual(self.ask(), 2)  # and that one is kept
            filecache.unhold()

    def test_the_age_of_a_kept_value_counts_from_before_it_was_made(self) -> None:
        filecache.keep(0.05)

        def slow() -> int:
            time.sleep(0.08)
            return self.make()

        with filecache.one_pass():
            filecache.held("snap\0/root\0tasks/one", slow)
        self.assertEqual(self.ask(), 2)  # older than the time already

    def test_outside_a_pass_it_is_always_made(self) -> None:
        filecache.keep(30)
        self.ask()
        self.assertEqual(filecache.held("snap\0/root\0tasks/one", self.make), 2)

    def test_unhold_drops_the_named_task_only_and_everything_for_a_name_nobody_has(self) -> None:
        filecache.keep(30)
        self.ask("snap\0/root\0tasks/one")
        self.ask("snap\0/root\0tasks/two")
        filecache.unhold("one")
        self.assertEqual(self.ask("snap\0/root\0tasks/two"), 2)  # still the kept one
        self.assertEqual(self.ask("snap\0/root\0tasks/one"), 3)  # made again
        filecache.unhold("a name the board shows that is no folder")
        self.assertEqual(self.ask("snap\0/root\0tasks/two"), 4)
        filecache.unhold()
        self.assertEqual(self.ask("snap\0/root\0tasks/two"), 5)

    def test_a_write_by_this_process_drops_what_is_kept(self) -> None:
        filecache.keep(30)
        self.ask()
        folder = Path(tempfile.mkdtemp())
        state.atomic_write(folder / "b.json", {})
        self.assertEqual(self.ask(), 2)

    def test_turning_it_off_drops_what_is_kept(self) -> None:
        filecache.keep(30)
        self.ask()
        filecache.keep(0)
        filecache.keep(30)
        self.assertEqual(self.ask(), 2)


class FileCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp())
        self.file = self.folder / "a.json"
        self.file.write_text('{"a": 1}', encoding="utf-8")
        self.age(self.file)
        self.addCleanup(filecache.enable, False)

    def age(self, path: Path) -> None:
        """A file written a while ago: only such a file is kept (a fresh one is read every time)."""
        old = time.time_ns() - 10 * filecache.FRESH_NS
        os.utime(path, ns=(old, old))

    def test_off_by_default_every_read_opens_the_file(self) -> None:
        self.assertFalse(filecache.enabled())
        OPENS.clear()
        filecache.read_text(self.file)
        filecache.read_text(self.file)
        self.assertEqual(opened(self.file), 2)

    def test_on_a_file_that_did_not_change_is_not_opened_again(self) -> None:
        filecache.enable()
        OPENS.clear()
        self.assertEqual(filecache.read_text(self.file), '{"a": 1}')
        self.assertEqual(filecache.read_text(self.file), '{"a": 1}')
        self.assertEqual(opened(self.file), 1)

    def test_a_change_is_seen_written_in_place_or_atomically_even_at_the_same_size(self) -> None:
        filecache.enable()
        filecache.read_text(self.file)
        self.file.write_text('{"a": 2}', encoding="utf-8")  # same size, in place
        self.assertEqual(filecache.read_text(self.file), '{"a": 2}')
        state.atomic_write(self.file, {"a": 3})
        self.assertEqual(json.loads(filecache.read_text(self.file)), {"a": 3})

    def test_a_fresh_file_is_read_every_time_so_two_writes_in_one_clock_tick_are_both_seen(self) -> None:
        """Windows: a coarse clock, and st_ctime is the creation time. Two in-place writes of the same size may carry the same stamp; a file this young is never kept."""
        filecache.enable()
        self.file.write_text('{"a": 2}', encoding="utf-8")
        stamp = self.file.stat().st_mtime_ns
        self.assertEqual(filecache.read_text(self.file), '{"a": 2}')
        self.file.write_text('{"a": 3}', encoding="utf-8")
        os.utime(self.file, ns=(stamp, stamp))  # the same time as the first write
        self.assertEqual(filecache.read_text(self.file), '{"a": 3}')

    def test_a_file_that_is_gone_raises_and_is_never_served_from_memory(self) -> None:
        filecache.enable()
        filecache.read_text(self.file)
        self.file.unlink()
        with self.assertRaises(OSError):
            filecache.read_text(self.file)

    def test_a_json_value_is_new_for_each_caller(self) -> None:
        filecache.enable()
        first = config.read_json(self.file)
        first["a"] = 99
        self.assertEqual(config.read_json(self.file), {"a": 1})

    def test_the_digest_is_kept_and_follows_a_change(self) -> None:
        filecache.enable()
        before = filecache.sha256(self.file)
        OPENS.clear()
        self.assertEqual(filecache.sha256(self.file), before)
        self.assertEqual(opened(self.file), 0)
        self.file.write_text('{"b": 1}', encoding="utf-8")
        self.assertNotEqual(filecache.sha256(self.file), before)

    def test_in_one_pass_a_fresh_file_is_read_once_and_a_write_of_this_process_is_still_read(self) -> None:
        """1.8.25: action-approvals.json gets the beat of every `harness wait` every few seconds, and each task's row of one board drawing asked for it."""
        filecache.enable()
        self.file.write_text('{"a": 5}', encoding="utf-8")  # fresh: never kept across passes
        with filecache.one_pass():
            OPENS.clear()
            filecache.read_text(self.file)
            filecache.read_text(self.file)
            self.assertEqual(opened(self.file), 1)
            state.atomic_write(self.file, {"a": 66})
            self.assertEqual(json.loads(filecache.read_text(self.file)), {"a": 66})
        OPENS.clear()
        filecache.read_text(self.file)
        self.assertEqual(opened(self.file), 1)  # the pass is over: a fresh file is read again

    def counted(self) -> dict:
        return dict(filecache.counts)

    def moved(self, before: dict) -> dict:
        return {key: filecache.counts[key] - before[key] for key in before}

    def test_in_one_pass_a_file_is_checked_once_and_the_second_read_makes_no_stat(self) -> None:
        filecache.enable()
        stats: List[str] = []
        real = os.stat
        with filecache.one_pass():
            before = self.counted()
            os.stat = lambda *args, **kwargs: (stats.append(str(args[0])), real(*args, **kwargs))[1]  # type: ignore[assignment]
            try:
                filecache.read_text(self.file)
                filecache.read_text(self.file)
                filecache.sha256(self.file)  # another kind of the same path: its own first check
                filecache.sha256(self.file)
            finally:
                os.stat = real  # type: ignore[assignment]
            self.assertEqual(stats.count(str(self.file)), 2)
            self.assertEqual(self.moved(before), {"stat": 2, "hit": 0, "miss": 2, "pass_hit": 2})

    def test_in_one_pass_a_change_by_another_process_waits_for_the_next_pass(self) -> None:
        filecache.enable()
        with filecache.one_pass():
            self.assertEqual(filecache.read_text(self.file), '{"a": 1}')
            self.file.write_text('{"a": 2}', encoding="utf-8")  # not through `state.atomic_write`: the pass does not know
            self.assertEqual(filecache.read_text(self.file), '{"a": 1}')
        with filecache.one_pass():
            self.assertEqual(filecache.read_text(self.file), '{"a": 2}')  # a change between two passes is seen

    def test_a_write_through_atomic_write_in_the_pass_is_seen_by_the_next_read_of_the_pass(self) -> None:
        filecache.enable()
        with filecache.one_pass():
            self.assertEqual(json.loads(filecache.read_text(self.file)), {"a": 1})
            digest = filecache.sha256(self.file)
            state.atomic_write(self.file, {"a": 7})
            self.assertEqual(json.loads(filecache.read_text(self.file)), {"a": 7})
            self.assertNotEqual(filecache.sha256(self.file), digest)

    def test_a_write_in_the_pass_drops_the_listing_of_its_folder_and_what_in_pass_made(self) -> None:
        filecache.enable()
        made: List[int] = []
        with filecache.one_pass():
            self.assertEqual(sorted(filecache.names(self.folder)), [("a.json", False)])
            filecache.in_pass("k", lambda: made.append(1))
            filecache.in_pass("k", lambda: made.append(2))
            self.assertEqual(made, [1])
            state.atomic_write(self.folder / "b.json", {})
            self.assertEqual(sorted(filecache.names(self.folder)), [("a.json", False), ("b.json", False)])
            filecache.in_pass("k", lambda: made.append(3))
            self.assertEqual(made, [1, 3])

    def test_outside_a_pass_every_read_still_stats(self) -> None:
        filecache.enable()
        self.age(self.folder)  # a folder changed a moment ago is listed every time
        before = self.counted()
        filecache.read_text(self.file)
        filecache.read_text(self.file)
        filecache.names(self.folder)
        filecache.names(self.folder)
        self.assertEqual(self.moved(before), {"stat": 4, "hit": 2, "miss": 2, "pass_hit": 0})

    def test_off_nothing_is_counted(self) -> None:
        before = self.counted()
        filecache.read_text(self.file)
        self.assertEqual(self.moved(before), {"stat": 0, "hit": 0, "miss": 0, "pass_hit": 0})

    def test_a_policy_is_merged_once_in_a_pass_and_each_caller_gets_its_own_copy(self) -> None:
        root = Path(tempfile.mkdtemp())
        (root / ".harness" / "policies").mkdir(parents=True)
        (root / ".harness" / "policies" / "demo.json").write_text('{"list": [1], "deep": {"x": 1}}', encoding="utf-8")
        filecache.enable()
        with filecache.one_pass():
            first = config.load_policy(root, "demo")
            first["list"].append(2)
            first["deep"]["x"] = 9
            (root / ".harness" / "policies" / "demo.json").write_text('{"list": [5]}', encoding="utf-8")  # another process: seen next pass
            self.assertEqual(config.load_policy(root, "demo"), {"list": [1], "deep": {"x": 1}})
        self.assertEqual(config.load_policy(root, "demo"), {"list": [5]})  # outside a pass: every call reads

    def test_the_folder_list_of_the_tasks_is_made_once_in_a_pass_and_each_caller_gets_its_own(self) -> None:
        root = Path(tempfile.mkdtemp())
        (root / tasks.TASKS_DIR / "t1").mkdir(parents=True)
        filecache.enable()
        with filecache.one_pass():
            first = tasks.folders(root)
            first.append("x")
            (root / tasks.TASKS_DIR / "t2").mkdir()
            self.assertEqual(tasks.folders(root), [f"{tasks.TASKS_DIR}/t1"])
        self.assertEqual(tasks.folders(root), [f"{tasks.TASKS_DIR}/t1", f"{tasks.TASKS_DIR}/t2"])

    def test_a_log_line_with_a_line_separator_in_its_text_stays_one_row(self) -> None:
        from core import logs

        filecache.enable()
        log = self.folder / "a.jsonl"
        log.write_text(json.dumps({"text": "one\u2028two"}, ensure_ascii=False) + "\n" + json.dumps({"n": 2}) + "\n{broken", encoding="utf-8")
        self.assertEqual(logs.read_lines(log), [{"text": "one\u2028two"}, {"n": 2}])

    def test_turned_off_it_forgets(self) -> None:
        filecache.enable()
        filecache.read_text(self.file)
        filecache.enable(False)
        OPENS.clear()
        filecache.read_text(self.file)
        self.assertEqual(opened(self.file), 1)


class TaskPageReadsTests(TaskCase):
    def test_one_task_row_reads_that_task_only(self) -> None:
        self.new()
        self.prompt("hello", session="s-another")
        self.new(name="another-task", session="s-another")
        other = tasks.state_file(self.root, next(task for task in tasks.folders(self.root) if task != TASK))
        OPENS.clear()
        row = tasklife.row_named(self.root, NAME)
        self.assertEqual((row or {}).get("name"), NAME)
        self.assertEqual(opened(other), 0)
        self.assertEqual(row, next(item for item in tasklife.list_tasks(self.root, True)["tasks"] if item["name"] == NAME))
        self.assertIsNone(tasklife.row_named(self.root, "no-such-task"))

    def test_a_closed_task_is_found_too(self) -> None:
        self.ready()
        self.run_cli("task", "close")
        self.assertEqual((tasklife.row_named(self.root, NAME) or {}).get("status"), "closed")

    def test_the_page_reads_the_tools_policy_once(self) -> None:
        self.new()
        calls: List[int] = []
        real = config.policy_or_empty

        def counted(root: Path, name: str):  # type: ignore[no-untyped-def]
            if name == "tools":
                calls.append(1)
            return real(root, name)

        config.policy_or_empty = counted  # type: ignore[assignment]
        self.addCleanup(setattr, config, "policy_or_empty", real)
        taskdesk.desk(self.root, NAME, (), False)
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
