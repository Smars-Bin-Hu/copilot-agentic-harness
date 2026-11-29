"""1.8.25: the board server reads a file again only when it changed, and a task page reads the tools policy once and one task's row, not every task's."""

from __future__ import annotations

import io
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock
from typing import Dict, List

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

    def test_a_value_made_from_a_kept_value_is_as_old_as_that_one(self) -> None:
        """Found by a review: the digests of a task's files were kept under their own key, made 119 s after the walk they used, and so kept a hand edit hidden for 230 s. A value made from a
        kept value now ends when that one does."""
        filecache.keep(120.0)
        clock = [1000.0]
        inner = [0]

        def walk() -> int:
            inner[0] += 1
            return inner[0]

        def digests() -> int:
            return 100 * filecache.held("walk\0/root\0tasks/one", walk)

        with mock.patch("time.monotonic", lambda: clock[0]):
            with filecache.one_pass():
                self.assertEqual(filecache.held("walk\0/root\0tasks/one", walk), 1)  # the walk, at 1000
            clock[0] = 1119.0
            with filecache.one_pass():
                self.assertEqual(filecache.held("list\0/root\0tasks/one", digests), 100)  # made from the walk of 1000
            clock[0] = 1125.0
            with filecache.one_pass():
                self.assertEqual(filecache.held("list\0/root\0tasks/one", digests), 200)  # 125 s after the walk: both made again
            self.assertEqual(inner[0], 2)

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

    def kept_keys(self, *keys: str) -> List[bool]:
        """Which of the keys still have their value kept (asking makes the missing ones again)."""
        out = []
        for key in keys:
            before = len(self.made)
            self.ask(key)
            out.append(len(self.made) == before)
        return out

    def test_unhold_drops_the_named_task_only_a_name_nobody_has_drops_nothing_and_no_name_drops_everything(self) -> None:
        filecache.keep(30)
        one, two = "snap\0/root\0tasks/one", "snap\0/root\0tasks/two"
        self.kept_keys(one, two)
        filecache.unhold("one")
        self.assertEqual(self.kept_keys(two, one), [True, False])  # still the kept one / made again
        filecache.unhold("a name the board shows that is no folder")
        self.assertEqual(self.kept_keys(one, two), [True, True])  # 1.9.x: nothing dropped
        filecache.unhold()
        self.assertEqual(self.kept_keys(one, two), [False, False])

    def test_a_write_by_this_process_drops_what_is_kept_for_that_task_only(self) -> None:
        filecache.keep(30)
        root = tempfile.mkdtemp()
        one, two = "snap\0" + root + "\0tasks/one", "snap\0" + root + "\0tasks/two"
        self.kept_keys(one, two)
        os.makedirs(os.path.join(root, "tasks", "one"))
        state.atomic_write(Path(root) / "tasks" / "one" / "b.json", {})
        self.assertEqual(self.kept_keys(two, one), [True, False])

    def test_a_write_outside_every_task_folder_drops_nothing(self) -> None:
        filecache.keep(30)
        root = tempfile.mkdtemp()
        one = "snap\0" + root + "\0tasks/one"
        self.kept_keys(one)
        os.makedirs(os.path.join(root, "tasks"))
        os.makedirs(os.path.join(root, "state"))
        state.atomic_write(Path(root) / "state" / "session.json", {})
        state.atomic_write(Path(root) / "tasks" / "register.json", {})  # in the tasks folder, in no task
        filecache.forget(os.path.join(root, "tasks", "onetwo", "x.md"))  # a name that only starts like the task
        self.assertEqual(self.kept_keys(one), [True])

    def test_forget_places_a_path_by_its_text_a_trailing_slash_a_folder_above_and_what_it_cannot_place(self) -> None:
        filecache.keep(30)
        root = tempfile.mkdtemp()
        keys = ["snap\0" + root + os.sep + "\0tasks/" + name for name in ("a", "b")]  # the root has a trailing separator

        def after(path: str) -> List[bool]:
            filecache.unhold()
            self.kept_keys(*keys)
            filecache.forget(path)
            return self.kept_keys(*keys)

        self.assertEqual(after(os.path.join(root, "tasks", "a", "deep", "x.md")), [False, True])
        self.assertEqual(after(os.path.join(root, "tasks", "b", "x.md")), [True, False])
        self.assertEqual(after(os.path.join(root, "tasks")), [False, False])  # a folder above the tasks: they may all have changed
        self.assertEqual(after("tasks/a/x.md"), [False, False])  # relative: cannot be placed
        self.assertEqual(after(os.path.join(root, "elsewhere", "x.md")), [True, True])

    def test_a_value_made_while_another_task_was_written_is_kept_and_one_made_while_its_own_task_was_written_is_not(self) -> None:
        filecache.keep(30)
        root = tempfile.mkdtemp()
        one = "snap\0" + root + "\0tasks/one"
        for drop, kept_after in ((lambda: filecache.forget(os.path.join(root, "tasks", "two", "x.md")), True), (lambda: filecache.unhold("two"), True),
                                 (lambda: filecache.forget(os.path.join(root, "tasks", "one", "x.md")), False), (lambda: filecache.forget("relative.md"), False),
                                 (lambda: filecache.unhold(), False), (lambda: filecache.unhold("one"), False)):
            filecache.unhold()

            def slow() -> int:
                drop()
                return self.make()

            with filecache.one_pass():
                filecache.held(one, slow)
            self.assertEqual(self.kept_keys(one), [kept_after])

    def test_the_note_of_the_drops_is_bounded_and_a_walk_that_outlives_it_is_not_kept(self) -> None:
        filecache.keep(30)
        root = tempfile.mkdtemp()
        one = "snap\0" + root + "\0tasks/one"

        def slow() -> int:
            for number in range(filecache.MAX_DROP_LOG + 5):
                filecache.forget(os.path.join(root, "tasks", "two", f"{number}.md"))
            return self.make()

        with filecache.one_pass():
            filecache.held(one, slow)
        self.assertEqual(self.kept_keys(one), [False])

    def test_keeping_is_true_only_in_a_pass_with_keep_on(self) -> None:
        self.assertFalse(filecache.keeping())
        filecache.keep(30)
        self.assertFalse(filecache.keeping())
        with filecache.one_pass():
            self.assertTrue(filecache.keeping())
        filecache.keep(0)
        with filecache.one_pass():
            self.assertFalse(filecache.keeping())

    def test_turning_it_off_drops_what_is_kept(self) -> None:
        filecache.keep(30)
        self.ask()
        filecache.keep(0)
        filecache.keep(30)
        self.assertEqual(self.ask(), 2)


class LenientTests(unittest.TestCase):
    """1.9.x: the task page's core never waits for a walk it had before: a `late` value that is gone is given as it was and made again in the background."""

    ONE = "snap.walk\0/root\0tasks/one"

    def setUp(self) -> None:
        filecache.enable()
        filecache.keep(120.0)
        self.made: List[int] = []
        self.addCleanup(filecache.enable, False)
        self.addCleanup(filecache.keep, 0)

    def make(self) -> int:
        self.made.append(1)
        return len(self.made)

    def ask(self, late: bool = True) -> int:
        with filecache.one_pass():
            return filecache.held(self.ONE, self.make, late=late)

    def lenient(self, late: bool = True) -> tuple:
        with filecache.one_pass():
            with filecache.lenient() as noted:
                return filecache.held(self.ONE, self.make, late=late), list(noted)

    def test_a_dropped_walk_is_given_as_it_was_and_noted_to_be_made_again(self) -> None:
        self.assertEqual(self.ask(), 1)
        filecache.unhold("one")
        got, noted = self.lenient()
        self.assertEqual(got, 1)  # no new walk
        self.assertEqual(self.made, [1])
        self.assertEqual([item[0] for item in noted], [self.ONE])
        filecache.refresh(*noted[0])
        self.assertEqual(self.made, [1, 1])
        self.assertEqual(self.ask(), 2)  # the new walk is the kept one now, nothing made
        self.assertEqual(len(self.made), 2)

    def test_a_walk_made_while_a_change_came_is_not_kept_but_is_the_one_a_lenient_caller_gets(self) -> None:
        self.assertEqual(self.ask(), 1)
        filecache.unhold("one")
        got, noted = self.lenient()
        self.assertEqual(got, 1)

        def make_while_changed() -> int:
            value = self.make()
            filecache.unhold("one")  # an agent wrote into the task while the walk ran
            return value

        filecache.refresh(self.ONE, make_while_changed)
        self.assertEqual(self.lenient()[0], 2)  # not the first walk any more: the newest one, though it is not kept
        self.assertEqual(len(self.made), 2)
        self.assertEqual(self.ask(late=False), 3)  # not kept: a caller that is not lenient walks

    def test_a_walk_that_is_still_kept_is_just_used_and_nothing_is_noted(self) -> None:
        self.ask()
        self.assertEqual(self.lenient(), (1, []))

    def test_without_a_walk_before_it_walks_once_and_keeps_it(self) -> None:
        self.assertEqual(self.lenient(), (1, []))
        self.assertEqual(self.ask(), 1)

    def test_a_value_that_is_not_late_waits_for_its_new_value_as_always(self) -> None:
        self.ask(late=False)
        filecache.unhold("one")
        self.assertEqual(self.lenient(late=False), (2, []))

    def test_outside_lenient_a_late_value_is_made_again(self) -> None:
        self.ask()
        filecache.unhold("one")
        self.assertEqual(self.ask(), 2)

    def test_a_walk_older_than_the_stale_limit_is_not_given(self) -> None:
        clock = [1000.0]
        with mock.patch("time.monotonic", lambda: clock[0]):
            self.ask()
            filecache.unhold("one")
            clock[0] += filecache.STALE_MAX_S + 1
            self.assertEqual(self.lenient(), (2, []))

    def test_a_walk_that_ran_out_is_given_too(self) -> None:
        clock = [1000.0]
        with mock.patch("time.monotonic", lambda: clock[0]):
            self.ask()
            clock[0] += 121.0  # the keep time is over: nothing dropped it
            got, noted = self.lenient()
        self.assertEqual((got, len(noted)), (1, 1))

    def test_a_value_made_from_a_stale_one_is_not_kept_for_the_later_drawings(self) -> None:
        derived: List[int] = []

        def listing() -> int:
            derived.append(1)
            return 100 * filecache.held(self.ONE, self.make, late=True)

        key = "snap.listing\0/root\0tasks/one"
        with filecache.one_pass():
            self.assertEqual(filecache.held(key, listing), 100)
        filecache.unhold("one")
        with filecache.one_pass():
            with filecache.lenient() as noted:
                self.assertEqual(filecache.held(key, listing), 100)  # from the old walk
        filecache.refresh(*noted[0])  # a new walk (2)
        with filecache.one_pass():
            self.assertEqual(filecache.held(key, listing), 200)  # the listing was made again from it: the old one was not kept

    def test_a_value_made_from_the_stale_one_after_it_was_asked_for_first_in_the_same_pass_is_not_kept_either(self) -> None:
        key = "snap.listing\0/root\0tasks/one"
        self.ask()
        filecache.unhold("one")
        with filecache.one_pass():
            with filecache.lenient() as noted:
                self.assertEqual(filecache.held(self.ONE, self.make, late=True), 1)  # the walk first: stale
                self.assertEqual(filecache.held(key, lambda: 100 * filecache.held(self.ONE, self.make, late=True)), 100)  # then what rests on it: the pass has the stale walk
        filecache.refresh(*noted[0])
        with filecache.one_pass():
            self.assertEqual(filecache.held(key, lambda: 100 * filecache.held(self.ONE, self.make, late=True)), 200)

    def test_a_pass_that_follows_does_not_remember_what_was_stale_before(self) -> None:
        self.ask()
        filecache.unhold("one")
        self.lenient()
        self.ask()  # a walk in a pass of its own: kept
        key = "snap.listing\0/root\0tasks/one"
        with filecache.one_pass():
            filecache.held(key, lambda: filecache.held(self.ONE, self.make, late=True))
        with filecache.one_pass():
            self.assertEqual(filecache.held(key, lambda: 99), filecache.held(key, lambda: 99))  # kept: the second ask is not made again
            self.assertNotEqual(filecache.held(key, lambda: 99), 99)

    def test_a_drop_while_the_walk_is_made_again_keeps_nothing(self) -> None:
        self.ask()
        filecache.unhold("one")
        _got, noted = self.lenient()

        def slow() -> int:
            filecache.unhold("one")  # the task changed while the walk ran
            return self.make()

        filecache.refresh(noted[0][0], slow)
        self.assertEqual(self.ask(), 3)  # made again, not the walk that began before the change

    def test_the_classic_board_keeps_nothing_and_is_never_lenient(self) -> None:
        filecache.keep(0)
        with filecache.one_pass():
            with filecache.lenient() as noted:
                self.assertEqual(filecache.held(self.ONE, self.make, late=True), 1)
                self.assertEqual(noted, [])


class StaleWalkTaskTests(unittest.TestCase):
    """1.9.x: a file changed while the core uses the last walk shows as soon as the new walk is kept (the hand edit, the agent's write)."""

    TASK = ".workspace/sandbox/tasks/t"

    def setUp(self) -> None:
        from modules.task import tasksnap

        self.snap = tasksnap
        self.root = Path(tempfile.mkdtemp())
        self.folder = self.root / self.TASK
        self.folder.mkdir(parents=True)
        self.old = time.time_ns() - 10 * filecache.FRESH_NS
        self.put("a.md", "a")
        filecache.enable()
        filecache.keep(120.0)
        self.addCleanup(filecache.enable, False)
        self.addCleanup(filecache.keep, 0)

    def put(self, name: str, text: str) -> None:
        path = self.folder / name
        path.write_text(text, encoding="utf-8")
        os.utime(path, ns=(self.old, self.old))

    def paths(self, lenient: bool) -> tuple:
        with filecache.one_pass():
            if not lenient:
                return [row["path"] for row in self.snap.listing(self.root, self.TASK)], []
            with filecache.lenient() as noted:
                return [row["path"] for row in self.snap.listing(self.root, self.TASK)], list(noted)

    def test_a_hand_edit_is_seen_after_the_keep_time_through_the_background_walk(self) -> None:
        self.assertEqual(self.paths(False)[0], ["a.md"])
        self.put("b.md", "b")  # by hand: nothing tells the board
        self.assertEqual(self.paths(True), (["a.md"], []))  # still kept
        filecache._held.clear()  # noqa: SLF001 - the keep time is over (the value is still the last one made)
        got, noted = self.paths(True)
        self.assertEqual(got, ["a.md"])  # the core does not wait
        self.assertEqual(len(noted), 1)
        for key, make in noted:
            filecache.refresh(key, make)
        self.assertEqual(self.paths(True), (["a.md", "b.md"], []))  # the next core has it

    def test_a_write_the_board_is_told_of_is_seen_after_the_new_walk(self) -> None:
        self.paths(False)
        self.put("c.md", "c")
        filecache.unhold("t")
        got, noted = self.paths(True)
        self.assertEqual(got, ["a.md"])
        self.assertEqual(len(noted), 1)
        for key, make in noted:
            filecache.refresh(key, make)
        self.assertEqual(self.paths(False)[0], ["a.md", "c.md"])


class EntryWalkTests(unittest.TestCase):
    """1.9.x: where the board keeps its walks, the files of a task come from the directory entries; same files, same order, same digests as the walk by `rglob`."""

    TASK = ".workspace/sandbox/tasks/t"

    def setUp(self) -> None:
        from modules.task import tasksnap

        self.snap = tasksnap
        self.root = Path(tempfile.mkdtemp())
        self.folder = self.root / self.TASK
        for name in ("a/b.txt", "a/c/d.txt", "a.txt", "a-b.txt", "A.md", "a b.txt", "_u.txt", "z.txt", "\u00e9.txt", "\u00e9/\u4e2d.txt", "z/.hidden", ".dotfile", "a/B.txt", "a.b/x.txt", "a0/x.txt"):
            path = self.folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(name, encoding="utf-8")
        (self.folder / "empty").mkdir()
        self.links: List[str] = []
        for name, target, is_folder in (("linkfile", "a.txt", False), ("linkdir", "a", True), ("broken", "nothing-here", False), ("a/inner-link", "../a.txt", False)):
            try:
                os.symlink(target, self.folder / name, target_is_directory=is_folder)
                self.links.append(name)
            except (OSError, NotImplementedError):
                pass
        old = time.time_ns() - 10 * filecache.FRESH_NS
        for path in self.folder.rglob("*"):
            if path.is_file() and not path.is_symlink():
                os.utime(path, ns=(old, old))
        self.addCleanup(filecache.enable, False)
        self.addCleanup(filecache.keep, 0)

    def old_list(self) -> List[tuple]:
        return [(path.relative_to(self.folder).as_posix(), path) for path in sorted(self.folder.rglob("*")) if path.is_file() and not path.is_symlink()]

    def test_the_entry_walk_gives_the_files_of_the_old_walk_in_its_order(self) -> None:
        got = filecache.walk_files(self.folder)
        self.assertEqual([(item[0], item[1]) for item in got], self.old_list())
        names = [item[0] for item in got]
        self.assertLess(names.index("a/b.txt"), names.index("a.txt"))  # by parts, not by text
        for link in self.links:
            self.assertNotIn(link, names)
            self.assertFalse(any(name.startswith(link + "/") for name in names))  # a link to a folder is not entered
        for relative, path, size, mtime_ns, info in got:
            self.assertEqual((size, mtime_ns), (path.stat().st_size, path.stat().st_mtime_ns))
            self.assertEqual(info.st_size, size)

    def test_a_folder_that_is_not_there_or_not_a_folder_gives_nothing(self) -> None:
        self.assertEqual(filecache.walk_files(self.root / "nothing"), [])
        self.assertEqual(filecache.walk_files(self.folder / "a.txt"), [])

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), "needs a folder that cannot be read")
    def test_a_folder_that_cannot_be_read_is_skipped_as_the_old_walk_does(self) -> None:
        shut = self.folder / "a" / "c"
        os.chmod(shut, 0)
        self.addCleanup(os.chmod, shut, 0o755)
        self.assertEqual([(item[0], item[1]) for item in filecache.walk_files(self.folder)], self.old_list())

    def test_the_rows_under_keeping_are_the_rows_of_the_old_walk(self) -> None:
        filecache.enable()
        outside = self.snap.walked(self.root, self.TASK)  # not in a pass: the old code
        self.assertGreater(len(outside), 5)
        filecache.keep(30)
        with filecache.one_pass():
            self.assertTrue(filecache.keeping())
            rows = self.snap.listing(self.root, self.TASK)
            files = self.snap.result_files(self.root, self.TASK)
        self.assertEqual(rows, outside)
        self.assertEqual(files, self.snap.found_files(self.root, self.TASK))
        self.assertEqual(self.snap.digest_of(rows), self.snap.digest_of(outside))

    def test_one_walk_by_entries_serves_the_files_and_their_digests_and_the_next_drawing(self) -> None:
        filecache.enable()
        filecache.keep(30)
        with mock.patch.object(filecache, "walk_files", wraps=filecache.walk_files) as walk:
            for _ in range(3):
                with filecache.one_pass():
                    self.snap.listing(self.root, self.TASK)
                    self.snap.result_files(self.root, self.TASK)
        self.assertEqual(walk.call_count, 1)

    def test_without_keeping_the_old_walk_runs_and_the_entry_walk_is_never_called(self) -> None:
        filecache.enable()
        want = self.snap.walked(self.root, self.TASK)
        with mock.patch.object(filecache, "walk_files", side_effect=AssertionError("the entry walk must not run here")):
            self.assertEqual(self.snap.listing(self.root, self.TASK), want)  # no pass
            self.assertEqual(self.snap.result_files(self.root, self.TASK), self.snap.found_files(self.root, self.TASK))
            with filecache.one_pass():  # a pass, but nothing is kept across drawings (the classic board)
                self.assertEqual(self.snap.listing(self.root, self.TASK), want)
            filecache.keep(30)
            filecache.keep(0)
            with filecache.one_pass():
                self.assertEqual(self.snap.listing(self.root, self.TASK), want)
            filecache.keep(30)
            self.assertEqual(self.snap.listing(self.root, self.TASK), want)  # keep on but outside a pass: a hook, the gate

    def test_a_digest_is_made_again_only_for_a_file_whose_size_or_time_changed(self) -> None:
        filecache.enable()
        filecache.keep(30)
        made: List[str] = []
        real = filecache._digest

        def counting(where: Path) -> str:
            made.append(where.name)
            return real(where)

        with mock.patch.object(filecache, "_digest", counting):
            with filecache.one_pass():
                first = self.snap.listing(self.root, self.TASK)
            total = len(made)
            self.assertEqual(total, len(first))
            filecache.unhold("t")
            with filecache.one_pass():
                self.snap.listing(self.root, self.TASK)
            self.assertEqual(len(made), total)  # nothing changed: all from the store
            longer = self.folder / "a.txt"
            old = time.time_ns() - 20 * filecache.FRESH_NS
            longer.write_text("longer than it was", encoding="utf-8")  # the size changed
            os.utime(longer, ns=(old, old))
            same_size = self.folder / "_u.txt"
            same_size.write_text(same_size.read_text(encoding="utf-8"), encoding="utf-8")  # same size, the time changed
            os.utime(same_size, ns=(old - 1_000_000_000, old - 1_000_000_000))
            filecache.unhold("t")
            with filecache.one_pass():
                changed = self.snap.listing(self.root, self.TASK)
        self.assertEqual(sorted(made[total:]), ["_u.txt", "a.txt"])
        self.assertEqual([row["bytes"] for row in changed if row["path"] == "a.txt"], [len("longer than it was")])

    def test_a_write_in_the_task_makes_the_next_drawing_walk_again_and_a_write_elsewhere_does_not(self) -> None:
        filecache.enable()
        filecache.keep(30)
        with mock.patch.object(filecache, "walk_files", wraps=filecache.walk_files) as walk:
            with filecache.one_pass():
                self.snap.listing(self.root, self.TASK)
            state.atomic_write(self.root / "session.json", {})
            with filecache.one_pass():
                self.snap.listing(self.root, self.TASK)
            self.assertEqual(walk.call_count, 1)
            state.atomic_write(self.folder / "new.json", {})
            with filecache.one_pass():
                rows = self.snap.listing(self.root, self.TASK)
            self.assertEqual(walk.call_count, 2)
        self.assertIn("new.json", [row["path"] for row in rows])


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
            self.assertEqual(self.moved(before), {"stat": 2, "hit": 0, "miss": 2, "pass_hit": 2, "held_hit": 0})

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
        self.assertEqual(self.moved(before), {"stat": 4, "hit": 2, "miss": 2, "pass_hit": 0, "held_hit": 0})

    def test_off_nothing_is_counted(self) -> None:
        before = self.counted()
        filecache.read_text(self.file)
        self.assertEqual(self.moved(before), {"stat": 0, "hit": 0, "miss": 0, "pass_hit": 0, "held_hit": 0})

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


class ChangesUnderKeepingTests(unittest.TestCase):
    """1.9.x: the Changes part in a pass of the board that keeps its walks compares a file with its fetched copy by stamp and kept digest; the result is the one of the plain read."""

    TASK = ".workspace/sandbox/tasks/t"

    def setUp(self) -> None:
        from modules.task import task as task_ops

        self.ops = task_ops
        self.root = Path(tempfile.mkdtemp())
        self.folder = self.root / self.TASK
        self.dev = self.folder / "DEV"
        self.base = self.folder / ".task" / "base"
        old = time.time_ns() - 10 * filecache.FRESH_NS
        self.keys: List[str] = []
        for key, fetched, edited in (
            ("repo/same.sql", "select 1\n", "select 1\n"), ("repo/sub/same2.sql", "a\nb\n", "a\nb\n"), ("repo/empty.txt", "", ""),
            ("repo/size.sql", "one\ntwo\n", "one\ntwo\nthree\n"), ("repo/samesize.sql", "abc\ndef\n", "abc\ndeg\n"), ("repo/newer.sql", "keep\n", "keep\n"),
            ("repo/becomes_folder.sql", "x\n", "x\n"), ("repo/missing_dev.sql", "x\n", None), ("repo/new.sql", None, "created\n"), ("repo/no_base.sql", None, "created too\n"),
            ("repo/bin.dat", "\xff\xfe", "\xff\xfd"),
        ):
            if fetched is not None:
                self.put(self.base / key, fetched, old)
            if edited is not None:
                self.put(self.dev / key, edited, old)
            self.keys.append(key)
        os.utime(self.dev / "repo/newer.sql", ns=(old + 5_000_000_000, old + 5_000_000_000))  # another time, the same content
        (self.dev / "repo/becomes_folder.sql").unlink()
        (self.dev / "repo/becomes_folder.sql").mkdir()
        self.put(self.dev / "repo/becomes_folder.sql/inner.sql", "x\n", old)
        try:
            os.symlink(str(self.dev / "repo/same.sql"), self.dev / "repo/link.sql")  # a link to a file with no copy fetched: a new file
        except (OSError, NotImplementedError):
            pass
        self.data = {"round": 1, "target_files": [key for key in self.keys if key != "repo/new.sql"], "manual_files": {}, "deletes": ["repo/gone.sql"]}
        self.put(self.base / "repo/gone.sql", "bye\n", old)
        self.addCleanup(filecache.enable, False)
        self.addCleanup(filecache.keep, 0)
        self.addCleanup(shutil.rmtree, str(self.root), True)

    @staticmethod
    def put(path: Path, text: str, when: int) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("latin-1") if "\xff" in text else text.encode("utf-8"))
        os.utime(path, ns=(when, when))

    def build(self):  # type: ignore[no-untyped-def]
        try:
            return self.ops.changes(self.root, self.TASK, self.data)
        except OSError as error:  # a broken link: the plain read raises, so must the other
            return "raised", type(error).__name__

    def test_the_result_is_the_one_of_the_plain_read_for_every_case(self) -> None:
        filecache.enable()
        plain = self.build()
        filecache.keep(30)
        with filecache.one_pass():
            self.assertTrue(filecache.keeping())
            kept = self.build()
        self.assertEqual(kept, plain)
        self.assertNotEqual(plain[0], "raised")
        actions = {item["path"]: item["action"] for item in plain[0]}
        self.assertEqual(actions["repo/same.sql"], "unchanged")
        self.assertEqual(actions["repo/newer.sql"], "unchanged")
        self.assertEqual(actions["repo/empty.txt"], "unchanged")
        self.assertEqual(actions["repo/size.sql"], "modify")
        self.assertEqual(actions["repo/samesize.sql"], "modify")
        self.assertEqual(actions["repo/new.sql"], "create")
        self.assertEqual(actions["repo/gone.sql"], "delete")

    @unittest.skipIf(os.name == "nt", "needs links")
    def test_a_broken_link_raises_the_same_error_as_the_plain_read(self) -> None:
        os.symlink(str(self.dev / "repo/nowhere"), self.dev / "repo/broken.sql")
        filecache.enable()
        plain = self.build()
        filecache.keep(30)
        with filecache.one_pass():
            kept = self.build()
        self.assertEqual(plain, ("raised", "FileNotFoundError"))
        self.assertEqual(kept, plain)

    def test_the_result_stays_the_same_when_the_files_move_between_two_builds(self) -> None:
        filecache.enable()
        filecache.keep(30)
        with filecache.one_pass():
            first = self.build()
        later = time.time_ns() - 8 * filecache.FRESH_NS
        self.put(self.dev / "repo/same.sql", "select 2\n", later)  # same size, another content
        self.put(self.dev / "repo/same2.sql", "n\n", later)
        (self.dev / "repo/sub/same2.sql").unlink()
        with filecache.one_pass():
            second = self.build()
        filecache.keep(0)
        filecache.enable(False)
        self.assertEqual(second, self.build())
        self.assertNotEqual(first, second)
        self.assertIn("modify", {item["action"] for item in second[0] if item["path"] == "repo/same.sql"})

    def test_a_second_build_of_a_task_that_did_not_move_checks_each_file_twice_not_five_times(self) -> None:
        other = ".workspace/sandbox/tasks/u"  # a task of unchanged files only: a changed file is read for its diff, as it must
        names = [f"many/f{index}.sql" for index in range(40)]
        for name in names:
            self.put(self.root / other / "DEV" / name, f"row {name}\n", time.time_ns() - 10 * filecache.FRESH_NS)
            self.put(self.root / other / ".task" / "base" / name, f"row {name}\n", time.time_ns() - 10 * filecache.FRESH_NS)
        self.data = {"round": 1, "target_files": names, "manual_files": {}, "deletes": []}
        self.TASK = other
        calls = {"stat": 0, "open": 0}
        real_stat, real_open = os.stat, io.open

        def counted_stat(*args, **kwargs):  # type: ignore[no-untyped-def]
            calls["stat"] += 1
            return real_stat(*args, **kwargs)

        def counted_open(*args, **kwargs):  # type: ignore[no-untyped-def]
            calls["open"] += 1
            return real_open(*args, **kwargs)

        def measured() -> Dict[str, int]:
            calls.update(stat=0, open=0)
            with mock.patch("os.stat", counted_stat), mock.patch("io.open", counted_open), mock.patch("pathlib.Path.open", lambda self, *a, **k: counted_open(self, *a, **k)):
                self.build()
            return dict(calls)

        before = measured()  # the plain read: a stat and two opens a file
        filecache.enable()
        filecache.keep(30)
        with filecache.one_pass():
            self.build()  # the first build hashes the files
        with filecache.one_pass():  # the next rebuild of the part, in another pass: nothing is read
            second = measured()
        self.assertEqual(before["open"], 80)  # (Python 3.9 calls its own copy of os.stat for `Path.is_file`: the stat count of the plain read is 40 or 0)
        self.assertIn(before["stat"], (0, 40))
        self.assertEqual((second["stat"], second["open"]), (80, 0))  # two stats a file (the file and its fetched copy)


class DirHeldTests(unittest.TestCase):
    """1.9.x: what is made of the entries of a folder many tasks share (the session logs) is kept across drawings by the folder's own stamp, and the three board-only paths of the row build (the folder list, DEV/ at its top, the
    approvals file) answer as they did."""

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(self.root), True)
        self.logs = self.root / "logs"
        self.logs.mkdir()
        for index in range(5):
            (self.logs / f"s{index}.jsonl").write_text("{}\n", encoding="utf-8")
        old = time.time() - 60
        os.utime(self.logs, (old, old))  # a folder changed a moment ago is never kept
        self.made: List[int] = []
        self.addCleanup(filecache.enable, False)
        self.addCleanup(filecache.keep, 0)

    def make(self) -> int:
        self.made.append(1)
        return len(self.made)

    def ask(self) -> int:
        with filecache.one_pass():
            return filecache.dir_held(self.logs, self.make)

    def test_it_makes_the_value_every_time_outside_a_board_that_keeps(self) -> None:
        self.assertEqual(filecache.dir_held(self.logs, self.make), 1)  # no pass: the command line, a hook
        self.assertEqual(filecache.dir_held(self.logs, self.make), 2)
        filecache.enable()
        self.assertEqual((self.ask(), self.ask()), (3, 4), "a pass but no keep: once a pass, as `in_pass`")

    def test_a_kept_value_serves_the_next_drawing_with_one_check_of_the_folder(self) -> None:
        filecache.enable()
        filecache.keep(120)
        self.assertEqual(self.ask(), 1)
        with mock.patch("os.stat", wraps=os.stat) as stat, mock.patch("os.scandir") as scandir:
            self.assertEqual(self.ask(), 1)
        self.assertEqual(len(stat.call_args_list), 1)
        scandir.assert_not_called()
        with filecache.one_pass():  # once in a pass
            self.assertEqual((filecache.dir_held(self.logs, self.make), filecache.dir_held(self.logs, self.make)), (1, 1))

    def test_the_time_of_keep_ending_makes_it_again(self) -> None:
        filecache.enable()
        filecache.keep(120)
        clock = [1000.0]
        with mock.patch("time.monotonic", lambda: clock[0]):
            self.assertEqual(self.ask(), 1)
            clock[0] = 1100.0
            self.assertEqual(self.ask(), 1)
            clock[0] = 1121.0
            self.assertEqual(self.ask(), 2)

    def test_a_file_added_or_a_drop_makes_it_again(self) -> None:
        filecache.enable()
        filecache.keep(120)
        self.assertEqual(self.ask(), 1)
        (self.logs / "new.jsonl").write_text("{}\n", encoding="utf-8")
        old = time.time() - 30
        os.utime(self.logs, (old, old))
        self.assertEqual(self.ask(), 2, "an entry came: the folder's stamp moved")
        filecache.unhold("")
        self.assertEqual(self.ask(), 3, "everything dropped")
        self.assertEqual(self.ask(), 3)
        filecache.forget(self.logs / "s9.jsonl")  # this process wrote in the folder
        self.assertEqual(self.ask(), 4)

    def test_a_folder_changed_a_moment_ago_is_not_kept(self) -> None:
        filecache.enable()
        filecache.keep(120)
        os.utime(self.logs, None)
        self.assertEqual((self.ask(), self.ask()), (1, 2))

    def test_child_sessions_lists_the_log_folder_once_for_the_board_and_every_time_elsewhere(self) -> None:
        from core.logs import logs_dir
        from modules.task import common

        folder = logs_dir(self.root) / "vscode"
        folder.mkdir(parents=True)
        for index in range(4):
            (folder / f"c{index}.jsonl").write_text(json.dumps({"parent_session_id": "p", "at": "2026-01-01T00:00:00+00:00"}) + "\n", encoding="utf-8")
        old = time.time() - 60
        os.utime(folder, (old, old))
        names = lambda: [item["session_id"] for item in common.child_sessions(self.root, "vscode", "p", "")]  # noqa: E731
        self.assertEqual(names(), ["c0", "c1", "c2", "c3"])
        real = os.scandir
        with mock.patch("os.scandir", wraps=real) as scanned:
            names()
            names()
        self.assertEqual(len(scanned.call_args_list), 2, "no pass: listed each time, as before")
        filecache.enable()
        filecache.keep(120)
        with filecache.one_pass():
            self.assertEqual(names(), ["c0", "c1", "c2", "c3"])
        with mock.patch("os.scandir", wraps=real) as scanned:
            with filecache.one_pass():
                self.assertEqual(names(), ["c0", "c1", "c2", "c3"])
        self.assertEqual(scanned.call_args_list, [], "the folder's stamp is the same: the listing of the last drawing serves")
        (folder / "c9.jsonl").write_text(json.dumps({"parent_session_id": "p", "at": "2026-01-02T00:00:00+00:00"}) + "\n", encoding="utf-8")
        os.utime(folder, (old + 1, old + 1))
        with filecache.one_pass():
            self.assertEqual(names(), ["c0", "c1", "c2", "c3", "c9"], "a new child log is seen at once")

    def test_the_folder_list_is_the_one_iterdir_gave_and_costs_one_listing(self) -> None:
        base = self.root / tasks.TASKS_DIR
        for name in ("b", "A", "a-1", ".hidden", "c"):
            (base / name).mkdir(parents=True)
        (base / "file.txt").write_text("x", encoding="utf-8")
        expected = [f"{tasks.TASKS_DIR}/{path.name}" for path in sorted(base.iterdir()) if path.is_dir() and not path.name.startswith(".")]
        self.assertEqual(tasks._folders(self.root), expected)  # noqa: SLF001
        self.assertEqual(tasks._folders(self.root / "nowhere"), [])  # noqa: SLF001
        with mock.patch("os.stat", wraps=os.stat) as stat:
            tasks._folders(self.root)  # noqa: SLF001
        self.assertLessEqual(len(stat.call_args_list), 1, "the folder itself: not one check for each task")

    def test_dev_listing_is_kept_by_a_board_that_keeps_and_read_each_time_elsewhere(self) -> None:
        task = f"{tasks.TASKS_DIR}/t"
        dev = self.root / task / tasks.DEV_NAME
        (dev / tasks.SERVER_NAME).mkdir(parents=True)
        self.assertTrue(tasks.by_hand_only(self.root, task))
        (dev / "repo").mkdir()
        self.assertFalse(tasks.by_hand_only(self.root, task), "no pass: listed again")
        filecache.enable()
        filecache.keep(120)
        with filecache.one_pass():
            self.assertFalse(tasks.by_hand_only(self.root, task))
        (dev / "repo").rmdir()
        with filecache.one_pass():
            self.assertFalse(tasks.by_hand_only(self.root, task), "kept until the hub says the task changed")
        filecache.unhold("t")
        with filecache.one_pass():
            self.assertTrue(tasks.by_hand_only(self.root, task))

    def test_a_missing_approvals_file_gives_no_entries_and_a_damaged_one_too(self) -> None:
        from core import approvals

        self.assertEqual(approvals._read(self.root), [])  # noqa: SLF001
        file = approvals.path(self.root)
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("{not json", encoding="utf-8")
        self.assertEqual(approvals._read(self.root), [])  # noqa: SLF001
        file.write_text(json.dumps({"entries": [{"code": "1"}, "x"]}), encoding="utf-8")
        self.assertEqual(approvals._read(self.root), [{"code": "1"}])  # noqa: SLF001

    def test_a_policy_layer_that_is_not_there_costs_one_check_in_a_pass_and_is_still_merged_when_it_is(self) -> None:
        policies = config.policies_dir(self.root)
        policies.mkdir(parents=True, exist_ok=True)
        (policies / "demo.json").write_text(json.dumps({"a": 1, "b": 1}), encoding="utf-8")
        filecache.enable()
        with filecache.one_pass():
            self.assertEqual(config.load_policy(self.root, "demo"), {"a": 1, "b": 1})
        (policies / f"demo{config.OVERRIDE_SUFFIX}").write_text(json.dumps({"b": 2}), encoding="utf-8")
        with filecache.one_pass():
            self.assertEqual(config.load_policy(self.root, "demo"), {"a": 1, "b": 2})
        self.assertEqual(config.load_policy(self.root, "demo"), {"a": 1, "b": 2})


class PrimeAndTailTests(unittest.TestCase):
    """1.9.x step 52: a file this process just wrote is not opened again by the drawing of the board that follows; a hook log's tail is read once in a drawing, whatever sizes are asked."""

    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp())
        self.file = self.folder / "a.json"
        filecache.enable()
        self.addCleanup(filecache.enable, False)

    def test_a_drawing_takes_what_this_process_just_wrote_with_no_open_and_a_stat_still_checks_it(self) -> None:
        state.atomic_write(self.file, {"a": 1})
        OPENS.clear()
        with filecache.one_pass():
            self.assertEqual(json.loads(filecache.read_text(self.file)), {"a": 1})
        self.assertEqual(opened(self.file), 0)
        self.assertGreaterEqual(filecache.primed_used[0], 1)
        state.atomic_write(self.file, {"a": 2})  # written again: the new file has its own stamp
        with filecache.one_pass():
            self.assertEqual(json.loads(filecache.read_text(self.file)), {"a": 2})
        self.file.write_text('{"a": 3}', encoding="utf-8")  # written in place by someone else, the same size
        with filecache.one_pass():
            self.assertEqual(json.loads(filecache.read_text(self.file)), {"a": 3})

    def test_a_change_by_another_process_at_the_same_size_is_not_hidden_by_what_was_primed(self) -> None:
        state.atomic_write(self.file, {"a": 1})
        other = self.folder / "b.json"
        other.write_text('{\n  "a": 2\n}\n', encoding="utf-8")
        os.replace(other, self.file)  # another writer puts a new file in place (a new inode)
        with filecache.one_pass():
            self.assertEqual(json.loads(filecache.read_text(self.file)), {"a": 2})

    def test_what_was_primed_is_never_used_outside_a_drawing_of_the_board(self) -> None:
        """The judging path (the gate, a hook judged inside the board's process) reads outside `one_pass`: it opens the file as before."""
        state.atomic_write(self.file, {"a": 1})
        OPENS.clear()
        before = filecache.primed_used[0]
        self.assertEqual(json.loads(filecache.read_text(self.file)), {"a": 1})
        self.assertEqual(opened(self.file), 1)
        self.assertEqual(filecache.primed_used[0], before)

    def test_what_was_primed_goes_after_the_freshness_time_and_when_the_cache_is_off(self) -> None:
        state.atomic_write(self.file, {"a": 1})
        key = [name for name in filecache._primed if name.endswith(str(self.file))][0]  # noqa: SLF001
        stamp, text, at = filecache._primed[key]  # noqa: SLF001
        filecache._primed[key] = (stamp, text, at - filecache.PRIME_S - 1)  # noqa: SLF001
        OPENS.clear()
        with filecache.one_pass():
            filecache.read_text(self.file)
        self.assertEqual(opened(self.file), 1)
        filecache.enable(False)
        self.assertEqual(len(filecache._primed), 0)  # noqa: SLF001
        state.atomic_write(self.file, {"a": 2})
        self.assertEqual(len(filecache._primed), 0)  # noqa: SLF001

    def test_the_bytes_written_are_the_bytes_of_the_plain_writer(self) -> None:
        value = {"b": [1, 2, {"c": "\u00e9\u2028"}], "a": None}
        state.atomic_write(self.file, value)
        on = self.file.read_bytes()
        state.atomic_write(self.folder / "compact.json", value, compact=True)
        on_compact = (self.folder / "compact.json").read_bytes()
        filecache.enable(False)
        state.atomic_write(self.file, value)
        state.atomic_write(self.folder / "compact.json", value, compact=True)
        self.assertEqual(self.file.read_bytes(), on)
        self.assertEqual((self.folder / "compact.json").read_bytes(), on_compact)

    def test_a_tail_is_read_once_in_a_drawing_for_every_size_asked_and_each_caller_gets_what_a_plain_read_gives(self) -> None:
        from core import logs

        log = self.folder / "s.jsonl"
        lines = [json.dumps({"n": at, "pad": "x" * 200}) for at in range(900)]
        log.write_text("\n".join(lines) + "\n", encoding="utf-8")
        sizes = (64 * 1024, 256 * 1024, 768 * 1024, 1000)
        filecache.enable(False)
        plain = {size: logs.read_tail(log, size) for size in sizes}
        filecache.enable()
        OPENS.clear()
        with filecache.one_pass():
            shared = {size: logs.read_tail(log, size) for size in sizes}
        self.assertEqual(shared, plain)
        self.assertEqual(opened(log), 1)
        self.assertLess(len(plain[1000]), len(plain[64 * 1024]))  # the sizes do differ
        OPENS.clear()
        with filecache.one_pass():  # the next drawing: the log grew, it is read again once
            with log.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps({"n": 900}) + "\n")
            logs.read_tail(log, 1000)
            logs.read_tail(log, 64 * 1024)
        self.assertEqual(opened(log), 2)  # the append above is one open, the shared read the other

    def test_a_missing_log_gives_nothing_and_a_tail_larger_than_the_shared_one_is_read_as_before(self) -> None:
        from core import logs

        with filecache.one_pass():
            self.assertEqual(logs.read_tail(self.folder / "none.jsonl", 100), [])
        big = self.folder / "big.jsonl"
        big.write_text("\n".join(json.dumps({"n": at}) for at in range(10)) + "\n", encoding="utf-8")
        with filecache.one_pass():
            self.assertEqual(len(logs.read_tail(big, logs.TAIL_SHARED + 1)), 10)


if __name__ == "__main__":
    unittest.main()
