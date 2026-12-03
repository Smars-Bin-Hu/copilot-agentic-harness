"""1.9.2 (P3), at the end of this file: what rarely changes rests in the board's process (`treewatch.rest_on`).

The two checks that do not walk the folders when nothing changed (hook concurrency, C1): `integrity.changes` / `integrity.status` (are the guardrail files what the person accepted?) and `hookserve.differs` (is the code on
disk the code this process loaded?). Both use `core/treewatch.py`: in a process with the memory on, a call stats the files and folders the last full walk saw and lists no folder when all are the same.

The one rule: for every kind of change, the answer with the memory is the answer of a full walk done fresh (the memory switched off), for both callers. And when nothing changed, the second ask lists 0 folders and opens 0 files.
"""

from __future__ import annotations

import builtins
import io
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any, Callable, Dict, List, Tuple
from unittest import mock

import support  # noqa: F401 - puts the engine on the path
from support import HarnessTestCase, counting_stats

import integrity
from core import config, filecache, targets, toolpacks, treewatch
from modules.task import hookserve, hostmemo

OLD = 1_000_000_000  # 2001: far enough in the past for the memory to trust a folder or file stamped with it
ASKER = {"py": [__import__("sys").version_info[0], __import__("sys").version_info[1]], "env": {name: os.environ[name] for name in ("TMPDIR", "TEMP", "TMP") if name in os.environ}}
PYTHON = [__import__("sys").version_info[0], __import__("sys").version_info[1]]


def put(root: Path, relative: str, text: str = "x = 1\n") -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def age(root: Path) -> None:
    """Stamp every file and folder of the tree with an old time: the memory trusts a walk only when nothing in it was changed in the last 2 s."""
    for folder, names, files in os.walk(root, topdown=False):
        for name in files + names:
            os.utime(os.path.join(folder, name), (OLD, OLD), follow_symlinks=False)
        os.utime(folder, (OLD, OLD))


def build(root: Path) -> None:
    put(root, ".harness/engine/hook.py", "a = 1\n")
    put(root, ".harness/engine/core/state.py", "b = 2\n")
    put(root, ".harness/engine/modules/task/deep.py", "c = 3\n")
    put(root, ".harness/bin/harness", "#!/bin/sh\n")
    put(root, ".github/hooks/harness.json", "{}\n")
    put(root, ".harness/toolpacks/p/pack.json", "{}\n")
    put(root, ".harness/registry.json", '{"version": "1.0.0"}\n')
    put(root, ".harness/policies/user.json", "{}\n")
    put(root, ".harness/policies/cli.json", "{}\n")
    put(root, ".harness/policies/user.override.json", "{}\n")


class Counted:
    """Counts the folder listings and the files opened inside the block."""

    def __enter__(self) -> "Counted":
        self.scans = self.lists = self.walks = self.opens = 0
        real_scandir, real_listdir, real_walk, real_open = os.scandir, os.listdir, os.walk, builtins.open

        def scandir(*args: Any, **kwargs: Any) -> Any:
            self.scans += 1
            return real_scandir(*args, **kwargs)

        def listdir(*args: Any, **kwargs: Any) -> Any:
            self.lists += 1
            return real_listdir(*args, **kwargs)

        def walk(*args: Any, **kwargs: Any) -> Any:
            self.walks += 1
            return real_walk(*args, **kwargs)

        def opened(*args: Any, **kwargs: Any) -> Any:
            self.opens += 1
            return real_open(*args, **kwargs)

        self.patches = [mock.patch("os.scandir", scandir), mock.patch("os.listdir", listdir), mock.patch("os.walk", walk), mock.patch("builtins.open", opened), mock.patch("io.open", opened)]
        for patch in self.patches:
            patch.start()
        return self

    def __exit__(self, *_args: Any) -> None:
        for patch in self.patches:
            patch.stop()

    def total(self) -> int:
        return self.scans + self.lists + self.walks + self.opens


class Watched(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = Path(tempfile.mkdtemp(prefix="treewatch-")).resolve()
        self.addCleanup(shutil.rmtree, str(self.temp), True)
        self.root = self.temp / "repo"
        self.engine = self.root / ".harness" / "engine"
        build(self.root)
        age(self.root)
        env = mock.patch.dict(os.environ, {"HARNESS_INTEGRITY_DIR": str(self.temp / "lists")})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(integrity._trees.clear)
        self.addCleanup(integrity._lists.clear)
        self.addCleanup(integrity._memo.clear)
        integrity._trees.clear()
        integrity._lists.clear()
        integrity._memo.clear()
        self.accept()
        self.service = hookserve.HookService(self.root, self.engine)
        self.service.loaded = hookserve.snapshot(self.root, self.engine)
        self.service.tree = treewatch.Tree(hookserve.watch_spec(self.root, self.engine))

    def accept(self) -> None:
        """The person accepts the files; the list is stamped old, as a list made at the start of a board long ago is."""
        integrity.accept(self.root)
        os.utime(str(integrity.list_path(self.root)), (OLD, OLD))

    # --- the two answers: with the memory, and by a full walk done fresh ---------------------------------------

    def memory(self) -> Tuple[List[str], Tuple[str, str], str, Dict[str, Any]]:
        with mock.patch.object(treewatch, "_on", True):
            return integrity.changes(self.root), integrity.status(self.root), self.service.differs(ASKER), self.service.current()

    def fresh(self) -> Tuple[List[str], Tuple[str, str], str, Dict[str, Any]]:
        with mock.patch.object(treewatch, "_on", False):
            now = hookserve.snapshot(self.root, self.engine)
            return integrity.changes(self.root), integrity.status(self.root), ("stale" if now != self.service.loaded else ""), now

    def warm(self) -> None:
        """Ask twice, so that the next ask is the one that the memory answers."""
        self.memory()
        self.memory()

    def same(self, label: str = "") -> Tuple[List[str], Tuple[str, str], str, Dict[str, Any]]:
        got, want = self.memory(), self.fresh()
        self.assertEqual(got, want, label)
        return got

    def kinds(self, change: Callable[[], None], integrity_sees: bool, code_sees: bool, label: str) -> None:
        self.warm()
        self.same("before " + label)
        change()
        got = self.same(label)
        self.assertEqual(bool(got[0]), integrity_sees, label + ": integrity")
        self.assertEqual(got[2] == "stale", code_sees, label + ": code")
        again = self.same("twice " + label)  # and the next ask, when the memory has been made again
        self.assertEqual(again, got)

    # --- every kind of change --------------------------------------------------------------------------------

    def test_nothing_changed(self) -> None:
        self.warm()
        got = self.same()
        self.assertEqual(got[0], [])
        self.assertEqual(got[2], "")

    def test_content_changed(self) -> None:
        self.kinds(lambda: put(self.root, ".harness/engine/hook.py", "a = 222222\n"), True, True, "content")

    def test_content_changed_in_a_deep_folder(self) -> None:
        self.kinds(lambda: put(self.root, ".harness/engine/modules/task/deep.py", "c = 333333\n"), True, True, "deep content")

    def test_only_the_time_changed(self) -> None:
        self.kinds(lambda: os.utime(self.engine / "hook.py", (OLD + 500, OLD + 500)), False, True, "time")

    def test_file_added(self) -> None:
        self.kinds(lambda: put(self.root, ".harness/engine/extra.py"), True, True, "added")

    def test_file_removed(self) -> None:
        self.kinds(lambda: (self.engine / "core" / "state.py").unlink(), True, True, "removed")

    def test_file_renamed(self) -> None:
        self.kinds(lambda: (self.engine / "hook.py").rename(self.engine / "hook2.py"), True, True, "renamed")

    def test_a_folder_renamed(self) -> None:
        self.kinds(lambda: (self.engine / "core").rename(self.engine / "core2"), True, True, "folder renamed")

    def test_new_folder_with_a_file_one_level(self) -> None:
        self.kinds(lambda: put(self.root, ".harness/engine/fresh/f.py"), True, True, "new folder")

    def test_new_folder_with_a_file_two_levels(self) -> None:
        self.kinds(lambda: put(self.root, ".harness/engine/one/two/f.py"), True, True, "new folders")

    def test_new_folder_with_a_file_in_another_watched_tree(self) -> None:
        self.kinds(lambda: put(self.root, ".github/hooks/sub/x.json"), True, True, "hooks folder")

    def test_pycache_appears_for_the_first_time(self) -> None:
        self.kinds(lambda: put(self.root, ".harness/engine/core/__pycache__/state.cpython-39.pyc", "bytes"), False, False, "pycache")

    def test_lock_and_tmp_files_appear(self) -> None:
        def change() -> None:
            put(self.root, ".harness/engine/a.lock")
            put(self.root, ".harness/engine/b.tmp")
            put(self.root, ".harness/engine/c.pyc")
        self.kinds(change, False, False, "lock and tmp")

    def test_a_policy_file_changes(self) -> None:
        self.kinds(lambda: put(self.root, ".harness/policies/user.json", '{"a": 1}\n'), True, False, "policy content")

    def test_a_policy_file_added(self) -> None:
        self.kinds(lambda: put(self.root, ".harness/policies/extra.json"), True, False, "policy added")

    def test_an_override_policy_added_is_not_watched(self) -> None:
        self.kinds(lambda: put(self.root, ".harness/policies/extra.override.json"), False, False, "override")

    def test_registry_changed_removed_and_back(self) -> None:
        self.kinds(lambda: put(self.root, ".harness/registry.json", '{"version": "2.0.0"}\n'), True, True, "registry")
        self.kinds(lambda: (self.root / ".harness" / "registry.json").unlink(), True, True, "registry removed")
        self.kinds(lambda: put(self.root, ".harness/registry.json", '{"version": "1.0.0"}\n'), False, True, "registry back")

    def test_a_watched_folder_that_was_missing_appears(self) -> None:
        shutil.rmtree(str(self.root / ".harness" / "bin"))
        shutil.rmtree(str(self.root / ".github"))
        age(self.root)
        self.accept()
        self.service.loaded = hookserve.snapshot(self.root, self.engine)

        def change() -> None:
            put(self.root, ".harness/bin/harness")
            put(self.root, ".github/hooks/harness.json")
        self.kinds(change, True, True, "missing folders")

    def test_a_watched_folder_removed(self) -> None:
        self.kinds(lambda: shutil.rmtree(str(self.root / ".harness" / "toolpacks")), True, True, "folder removed")

    def test_the_accepted_list_changed(self) -> None:
        self.warm()
        put(self.root, ".harness/engine/hook.py", "a = 999999\n")
        self.assertTrue(self.same("changed")[0])
        self.same("again")
        self.accept()  # the person accepts it: the list is another file now
        self.assertEqual(self.same("accepted")[0], [])
        self.same("accepted again")

    def test_the_accepted_list_gone_or_broken(self) -> None:
        self.warm()
        path = integrity.list_path(self.root)
        path.write_text("not json", encoding="utf-8")
        self.assertEqual(self.same("broken")[0], [])
        path.unlink()
        self.assertEqual(self.same("gone")[0], [])

    def test_a_change_within_two_seconds_of_the_walk(self) -> None:
        for path in (self.engine / "hook.py", self.engine):  # a tree that was just changed is not trusted
            os.utime(path, None)
        self.warm()
        self.same("fresh")
        tree = integrity._trees[str(self.root)]
        self.assertFalse(tree.trusted)
        self.assertFalse(self.service.tree.trusted)
        put(self.root, ".harness/engine/hook.py", "a = 1\n")  # the same size and perhaps the same tick of the clock
        os.utime(self.engine / "hook.py", ns=(os.stat(self.engine / "hook.py").st_atime_ns, os.stat(self.engine).st_mtime_ns))
        self.same("racy")
        put(self.root, ".harness/engine/more.py")
        self.assertTrue(self.same("racy add")[0])

    def test_a_tree_is_trusted_once_its_times_are_old(self) -> None:
        self.warm()
        self.assertTrue(integrity._trees[str(self.root)].trusted)
        self.assertTrue(self.service.tree.trusted)

    # --- no listing, no opening when nothing changed ------------------------------------------------------------

    def test_a_second_ask_lists_no_folder_and_opens_no_file(self) -> None:
        with mock.patch.object(treewatch, "_on", True):
            with Counted() as first:
                one = (integrity.changes(self.root), integrity.status(self.root), self.service.differs(ASKER))
            self.assertGreater(first.scans, 10)  # the first ask walks: the counter counts
            self.assertGreater(first.opens, 0)  # (it opens the list)
            integrity.status(self.root)
            self.service.differs(ASKER)
            with Counted() as second:
                two = (integrity.changes(self.root), integrity.status(self.root), self.service.differs(ASKER), self.service.current())
            self.assertEqual((second.scans, second.lists, second.walks, second.opens), (0, 0, 0, 0))
            self.assertEqual(one, two[:3])
            with Counted() as third:  # also the problem the hook reads
                self.assertEqual(integrity.problem(self.root), "")
            self.assertEqual(third.total(), 0)

    def test_a_second_ask_with_a_change_not_hashed_twice(self) -> None:
        put(self.root, ".harness/engine/hook.py", "a = 777777\n")
        age(self.root)
        with mock.patch.object(treewatch, "_on", True):
            first = integrity.changes(self.root)
            integrity.changes(self.root)
            with Counted() as counted:
                second = integrity.changes(self.root)
        self.assertEqual(first, second)
        self.assertEqual(first, [".harness/engine/hook.py (changed)"])
        self.assertEqual(counted.total(), 0)

    def test_without_the_memory_every_ask_walks(self) -> None:
        with mock.patch.object(treewatch, "_on", False):
            integrity.changes(self.root)
            with Counted() as counted:
                integrity.changes(self.root)
            self.assertGreater(counted.walks, 0)
        self.assertEqual(integrity._trees, {})  # a hook process of its own makes no memory

    def test_the_answer_is_not_a_walk_done_again_after_a_time(self) -> None:
        self.warm()
        time.sleep(0.05)
        with Counted() as counted, mock.patch.object(treewatch, "_on", True):
            integrity.changes(self.root)
            self.service.current()
        self.assertEqual(counted.total(), 0)  # nothing is cached by time: every ask stats everything, and it is the stat that says nothing changed

    # --- two threads --------------------------------------------------------------------------------------------

    def test_two_threads_asking_at_once_get_the_answers_of_one_after_the_other(self) -> None:
        self.warm()
        put(self.root, ".harness/engine/new.py")
        (self.engine / "hook.py").unlink()
        want = self.fresh()
        results: List[Any] = []
        errors: List[BaseException] = []
        barrier = threading.Barrier(6)

        def ask() -> None:
            try:
                barrier.wait()
                for _ in range(5):
                    results.append(self.memory())
            except BaseException as error:  # noqa: BLE001
                errors.append(error)

        with mock.patch.object(treewatch, "_on", True):
            threads = [threading.Thread(target=ask) for _ in range(6)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 30)
        for got in results:
            self.assertEqual(got, want)

    def test_a_change_while_threads_ask_is_seen_by_every_ask_after_it(self) -> None:
        self.warm()
        stop = threading.Event()
        seen: List[Tuple[float, bool]] = []

        def ask() -> None:
            with mock.patch.object(treewatch, "_on", True):
                while not stop.is_set():
                    now = time.monotonic()
                    seen.append((now, bool(integrity.changes(self.root))))

        with mock.patch.object(treewatch, "_on", True):
            threads = [threading.Thread(target=ask) for _ in range(3)]
            for thread in threads:
                thread.start()
            time.sleep(0.1)
            put(self.root, ".harness/engine/late.py")
            changed_at = time.monotonic()
            time.sleep(0.2)
            stop.set()
            for thread in threads:
                thread.join()
        self.assertTrue(seen)
        for began, found in seen:
            if began > changed_at:
                self.assertTrue(found, "an ask that began after the change did not see it")

    def test_a_tree_that_cannot_answer_says_so(self) -> None:
        tree = treewatch.Tree(treewatch.Spec(trees=(str(self.engine),)))
        with mock.patch.object(tree, "_walk", side_effect=RuntimeError("no")):
            self.assertIsNone(tree.files())
        with mock.patch.object(treewatch.Tree, "files", side_effect=RuntimeError("no")), mock.patch.object(treewatch, "_on", True):
            self.assertEqual(integrity.changes(self.root), integrity.changes(self.root))  # the full walk, as always

    def test_a_folder_that_cannot_be_listed_is_walked_every_time(self) -> None:
        self.warm()
        tree = self.service.tree
        real = os.scandir

        def broken(path: Any, *args: Any, **kwargs: Any) -> Any:
            if str(path).endswith("modules"):
                raise PermissionError(13, "no")
            return real(path, *args, **kwargs)

        with mock.patch("os.scandir", broken):
            tree.forget()
            tree.files()
        self.assertFalse(tree.trusted)


# --- 1.9.2 (P3): the rest ---------------------------------------------------------------------------------------------------------------------------

REST_OLD = 1_000_000_000


class RestClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class RestCase(HarnessTestCase):
    def setUp(self) -> None:
        super().setUp()
        (self.root / ".harness" / "runtime").mkdir(parents=True, exist_ok=True)
        self.clock = RestClock()
        self.addCleanup(treewatch.rest_off)
        env = mock.patch.dict(os.environ, {"HARNESS_INTEGRITY_DIR": str(self.root.parent / (self.root.name + "-lists"))})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(shutil.rmtree, str(self.root.parent / (self.root.name + "-lists")), True)

    def rest(self, seconds: float = 4 * 3600.0) -> None:
        treewatch.rest_on(self.root, seconds, self.clock)

    def policy(self, name: str, text: str, layer: str = "") -> Path:
        path = self.root / ".harness" / "policies" / f"{name}{layer}.json"
        path.write_text(text, encoding="utf-8")
        return path


class GenerationTests(RestCase):
    def test_a_process_that_does_not_rest_works_every_time(self) -> None:
        calls: List[int] = []
        self.assertIsNone(treewatch.rest_gen())
        for _ in range(3):
            treewatch.rested("k", lambda: calls.append(1) or 7)
        self.assertEqual(len(calls), 3)
        self.assertFalse(treewatch.rest_path(self.root / ".harness" / "policies" / "user.json"))

    def test_an_answer_stands_for_the_generation_and_not_longer(self) -> None:
        self.rest(100.0)
        calls: List[int] = []
        for _ in range(5):
            self.assertEqual(treewatch.rested("k", lambda: calls.append(1) or 7), 7)
        self.assertEqual(len(calls), 1)
        self.clock.now += 99
        treewatch.rested("k", lambda: calls.append(1) or 7)
        self.assertEqual(len(calls), 1)
        self.clock.now += 2  # the generation is over
        treewatch.rested("k", lambda: calls.append(1) or 7)
        self.assertEqual(len(calls), 2)

    def test_four_hours_is_the_default(self) -> None:
        treewatch.rest_on(self.root, None, self.clock)
        calls: List[int] = []
        treewatch.rested("k", lambda: calls.append(1))
        self.clock.now += 4 * 3600 - 1
        treewatch.rested("k", lambda: calls.append(1))
        self.assertEqual(len(calls), 1)
        self.clock.now += 2
        treewatch.rested("k", lambda: calls.append(1))
        self.assertEqual(len(calls), 2)

    def test_a_poke_ends_the_generation_at_once(self) -> None:
        self.rest()
        calls: List[int] = []
        treewatch.rested("k", lambda: calls.append(1))
        treewatch.poke(self.root)
        treewatch.rested("k", lambda: calls.append(1))
        self.assertEqual(len(calls), 2)

    def test_a_poke_of_another_process_is_seen_by_the_marker_within_five_seconds(self) -> None:
        self.rest()
        calls: List[int] = []
        treewatch.rested("k", lambda: calls.append(1))
        with mock.patch.object(treewatch, "_rest", None):  # the command line: it does not rest, but it writes the marker
            treewatch.poke(self.root)
        self.assertTrue((self.root / ".harness" / "runtime" / "rest-poke").is_file())
        treewatch.rested("k", lambda: calls.append(1))
        self.assertEqual(len(calls), 1, "the marker is not looked at again before MARKER_EVERY")
        self.clock.now += treewatch.MARKER_EVERY + 0.1
        treewatch.rested("k", lambda: calls.append(1))
        self.assertEqual(len(calls), 2)
        self.clock.now += treewatch.MARKER_EVERY + 0.1  # and the one marker is not a poke every time
        treewatch.rested("k", lambda: calls.append(1))
        self.assertEqual(len(calls), 2)

    def test_the_marker_is_looked_at_with_one_stat_at_most_every_five_seconds(self) -> None:
        self.rest()
        treewatch.rested("k", lambda: 1)
        with counting_stats() as seen:
            for _ in range(200):
                treewatch.rested("k", lambda: 1)
        self.assertEqual(len(seen), 0)
        self.clock.now += treewatch.MARKER_EVERY + 0.1
        with counting_stats() as seen:
            for _ in range(200):
                treewatch.rested("k", lambda: 1)
        self.assertEqual(len(seen), 1)

    def test_a_poke_during_the_work_keeps_the_answer_from_being_kept(self) -> None:
        self.rest()
        calls: List[int] = []

        def make() -> int:
            calls.append(1)
            treewatch.poke(self.root)
            return 1

        treewatch.rested("k", make)
        treewatch.rested("k", make)
        self.assertEqual(len(calls), 2)

    def test_an_error_is_not_kept(self) -> None:
        self.rest()
        calls: List[int] = []

        def make() -> int:
            calls.append(1)
            raise ValueError("no")

        for _ in range(2):
            with self.assertRaises(ValueError):
                treewatch.rested("k", make)
        self.assertEqual(len(calls), 2)

    def test_an_answer_that_says_something_is_wrong_rests_only_a_few_seconds(self) -> None:
        self.rest()
        calls: List[int] = []
        bad = lambda: calls.append(1) or ["x (changed)"]  # noqa: E731
        for _ in range(3):
            treewatch.rested("k", bad, clean=lambda value: not value)
        self.assertEqual(len(calls), 1)
        self.clock.now += treewatch.PROBLEM_S + 0.1
        treewatch.rested("k", bad, clean=lambda value: not value)
        self.assertEqual(len(calls), 2)

    def test_a_caller_that_changes_what_it_gets_changes_nobody_elses(self) -> None:
        self.rest()
        got = treewatch.rested("k", lambda: {"a": [1]}, deep=True)
        got["a"].append(2)
        self.assertEqual(treewatch.rested("k", lambda: {"a": [9]}, deep=True), {"a": [1]})

    def test_what_rests_is_named(self) -> None:
        self.rest()
        folder = self.root / ".harness"
        for name in ("policies/user.json", "toolpacks/p/toolpack.json", "runtime/toolpacks.json"):
            self.assertTrue(treewatch.rest_path(folder / name), name)
        for name in ("registry.json", "runtime/state/vscode/s.json", "engine/hook.py"):
            self.assertFalse(treewatch.rest_path(folder / name), name)
        treewatch.rest_add(self.root / "kb")
        self.assertTrue(treewatch.rest_path(self.root / "kb" / "company" / "config.json"))
        self.assertFalse(treewatch.rest_path(self.root / "kb2" / "x.json"))

    def test_a_write_of_a_policy_by_the_harness_is_a_poke_and_a_write_of_a_task_is_not(self) -> None:
        self.rest()
        treewatch.counts["poked"] = 0
        treewatch.touched(self.root / ".harness" / "policies" / "user.override.json")
        treewatch.touched(self.root / ".harness" / "runtime" / "state" / "identities.json")
        treewatch.touched(self.root / "tasks" / "a" / ".task" / "task.json")
        treewatch.touched(self.root / ".harness" / "runtime" / "state" / "vscode" / "s.json")
        self.assertEqual(treewatch.counts["poked"], 2)


class IntegrityRestTests(RestCase):
    def setUp(self) -> None:
        super().setUp()
        (self.root / ".harness" / "engine").mkdir(parents=True, exist_ok=True)
        (self.root / ".harness" / "engine" / "hook.py").write_text("a = 1\n", encoding="utf-8")
        self.accepted = integrity.accept(self.root)

    def test_a_clean_check_stands_until_the_next_generation_and_a_poke_looks_again(self) -> None:
        self.rest()
        self.assertEqual(integrity.changes(self.root), [])
        (self.root / ".harness" / "engine" / "hook.py").write_text("a = 2222\n", encoding="utf-8")
        self.assertEqual(integrity.changes(self.root), [], "not looked at again: a hand edit waits for the next generation")
        treewatch.poke(self.root)
        self.assertEqual(integrity.changes(self.root), [".harness/engine/hook.py (changed)"])

    def test_four_hours_later_the_hand_edit_is_seen(self) -> None:
        self.rest()
        self.assertEqual(integrity.status(self.root), ("", ""))
        (self.root / ".harness" / "engine" / "hook.py").write_text("a = 2222\n", encoding="utf-8")
        self.assertEqual(integrity.status(self.root), ("", ""))
        self.clock.now += 4 * 3600 + 1
        words, why = integrity.status(self.root)
        self.assertIn("hook.py (changed)", words)
        self.assertEqual(why, "changed")

    def test_a_problem_is_looked_at_again_after_a_few_seconds_so_a_fix_shows(self) -> None:
        (self.root / ".harness" / "engine" / "hook.py").write_text("a = 2222\n", encoding="utf-8")
        self.rest()
        self.assertTrue(integrity.status(self.root)[0])
        (self.root / ".harness" / "engine" / "hook.py").write_text("a = 1\n", encoding="utf-8")
        self.clock.now += treewatch.PROBLEM_S + 0.1
        self.assertEqual(integrity.status(self.root), ("", ""))

    def test_accepting_tells_the_board_at_once(self) -> None:
        self.rest()
        self.assertEqual(integrity.changes(self.root), [])
        (self.root / ".harness" / "engine" / "hook.py").write_text("a = 3\n", encoding="utf-8")
        integrity.accept(self.root)  # the person accepts the new file: the check looks again at once, and finds it as accepted
        self.assertEqual(integrity.changes(self.root), [])
        (self.root / ".harness" / "engine" / "hook.py").write_text("a = 4\n", encoding="utf-8")
        self.assertEqual(integrity.changes(self.root), [], "and rests again")

    def test_a_check_for_a_list_the_caller_hands_over_is_always_made(self) -> None:
        self.rest()
        listed = integrity.read(self.root)
        self.assertEqual(integrity.changes(self.root, listed), [])
        (self.root / ".harness" / "engine" / "hook.py").write_text("a = 5\n", encoding="utf-8")
        self.assertTrue(integrity.changes(self.root, listed))

    def test_without_the_rest_every_ask_looks(self) -> None:
        self.assertEqual(integrity.changes(self.root), [])
        (self.root / ".harness" / "engine" / "hook.py").write_text("a = 6\n", encoding="utf-8")
        self.assertTrue(integrity.changes(self.root))

    def test_a_hundred_asks_of_a_clean_check_stat_nothing(self) -> None:
        self.rest()
        integrity.status(self.root)
        integrity.changes(self.root)
        with counting_stats() as seen:
            for _ in range(100):
                integrity.status(self.root)
                integrity.changes(self.root)
        self.assertEqual([path for path in seen if ".harness" in path and "rest-poke" not in path], [])


class HookServiceRestTests(RestCase):
    def setUp(self) -> None:
        super().setUp()
        self.engine = self.root.resolve() / ".harness" / "engine"
        self.engine.mkdir(parents=True, exist_ok=True)
        (self.engine / "hook.py").write_text("a = 1\n", encoding="utf-8")
        self.service = hookserve.HookService(self.root, self.engine)
        self.service.loaded = hookserve.snapshot(self.service.root, self.engine)  # the service names the folders by their resolved paths
        self.asker = {"py": [__import__("sys").version_info[0], __import__("sys").version_info[1]], "env": {name: os.environ[name] for name in ("TMPDIR", "TEMP", "TMP") if name in os.environ}}

    def test_the_code_on_disk_is_looked_at_once_for_a_generation_not_for_each_call(self) -> None:
        self.rest()
        looked: List[int] = []
        real = self.service.current
        self.service.current = lambda: looked.append(1) or real()  # type: ignore[assignment]
        for _ in range(20):
            self.assertEqual(self.service.differs(self.asker), "")
        self.assertEqual(len(looked), 1)
        (self.engine / "hook.py").write_text("a = 22222\n", encoding="utf-8")
        self.assertEqual(self.service.differs(self.asker), "", "a hand edit waits for the next generation")
        treewatch.poke(self.root)
        self.assertEqual(self.service.differs(self.asker), "stale")
        self.assertEqual(self.service.differs(self.asker), "stale", "a stale answer is not rested")

    def test_the_other_checks_of_a_call_are_still_made_for_each_call(self) -> None:
        self.rest()
        self.assertEqual(self.service.differs(self.asker), "")
        self.assertEqual(self.service.differs(dict(self.asker, py=[1, 1])), "python")

    def test_without_the_rest_each_call_looks(self) -> None:
        looked: List[int] = []
        real = self.service.current
        self.service.current = lambda: looked.append(1) or real()  # type: ignore[assignment]
        for _ in range(3):
            self.service.differs(self.asker)
        self.assertEqual(len(looked), 3)


class PolicyRestTests(RestCase):
    def test_the_merged_policy_stands_for_the_generation_and_each_caller_has_its_own_copy(self) -> None:
        self.policy("zz", json.dumps({"a": {"b": 1}}))
        self.rest()
        got = config.load_policy(self.root, "zz")
        got["a"]["b"] = 99  # a caller changes what it gets
        self.assertEqual(config.load_policy(self.root, "zz"), {"a": {"b": 1}})
        self.policy("zz", json.dumps({"a": {"b": 2}}), ".override")
        self.assertEqual(config.load_policy(self.root, "zz"), {"a": {"b": 1}}, "a hand edit waits")
        treewatch.poke(self.root)
        self.assertEqual(config.load_policy(self.root, "zz"), {"a": {"b": 2}})

    def test_a_policy_that_cannot_be_read_raises_each_time(self) -> None:
        self.policy("zz", "{broken")
        self.rest()
        for _ in range(2):
            with self.assertRaises(ValueError):
                config.load_policy(self.root, "zz")
        self.policy("zz", "{}")
        treewatch.poke(self.root)
        self.assertEqual(config.load_policy(self.root, "zz"), {})

    def test_a_policy_read_in_a_resting_board_stats_no_file(self) -> None:
        self.policy("zz", "{}")
        self.rest()
        config.load_policy(self.root, "zz")
        config.policy_or_empty(self.root, "tools")
        with counting_stats() as seen:
            for _ in range(50):
                config.load_policy(self.root, "zz")
                config.policy_or_empty(self.root, "tools")
        self.assertEqual([path for path in seen if "policies" in path], [])

    def test_a_save_of_the_settings_by_the_board_is_seen_at_once(self) -> None:
        from core import state

        self.rest()
        self.assertEqual(config.policy_or_empty(self.root, "user").get("language"), config.policy_or_empty(self.root, "user").get("language"))
        state.atomic_write(config.override_path(self.root, "user"), {"language": "zh"})  # `filecache.forget` tells the rest
        self.assertEqual(config.policy_or_empty(self.root, "user").get("language"), "zh")

    def test_the_knowledge_bases_stand_for_the_generation(self) -> None:
        self.rest()
        first = targets.knowledge_bases(self.root)
        self.policy("target", json.dumps({"repos": {"kb": {"path": str(self.root / "elsewhere"), "knowledge_base": True}}}), ".override")
        self.assertEqual(targets.knowledge_bases(self.root), first)
        treewatch.poke(self.root)
        self.assertIn("kb", [name for name, _folder in targets.knowledge_bases(self.root)])
        self.assertTrue(treewatch.rest_path(self.root / "elsewhere" / "company" / "config.json"), "what is read from a knowledge base rests with it")


    def test_the_company_folder_and_what_is_found_in_place_stand_for_the_generation(self) -> None:
        from core import company

        kb = self.root / "knowledge-base"
        (kb / "company").mkdir(parents=True)
        (kb / "domains" / "d").mkdir(parents=True)
        (kb / "domains" / "d" / "x.md").write_text("x", encoding="utf-8")
        self.rest()
        folder, found = targets.company_folder(self.root), company.found_in_place(self.root)
        self.assertEqual(folder, kb / "company")
        shutil.rmtree(kb / "company")
        shutil.rmtree(kb / "domains")
        self.assertEqual((targets.company_folder(self.root), company.found_in_place(self.root)), (folder, found), "the folders are not looked at again")
        treewatch.poke(self.root)
        self.assertIsNone(targets.company_folder(self.root))
        self.assertEqual(company.found_in_place(self.root), [])


class FileCacheRestTests(RestCase):
    def setUp(self) -> None:
        super().setUp()
        filecache.enable()
        self.addCleanup(filecache.enable, False)
        self.path = self.root / ".harness" / "policies" / "zz.json"
        self.path.write_text('{"a": 1}', encoding="utf-8")
        os.utime(self.path, (REST_OLD, REST_OLD))

    def test_a_file_that_rests_is_checked_once_for_the_generation(self) -> None:
        self.rest()
        self.assertEqual(filecache.read_text(self.path), '{"a": 1}')
        with counting_stats() as seen:
            for _ in range(20):
                filecache.read_text(self.path)
        self.assertEqual(seen, [])
        os.utime(self.path, (REST_OLD + 5, REST_OLD + 5))
        self.path.write_text('{"a": 2222}', encoding="utf-8")
        self.assertEqual(filecache.read_text(self.path), '{"a": 1}')
        treewatch.poke(self.root)
        self.assertEqual(filecache.read_text(self.path), '{"a": 2222}')

    def test_a_file_that_is_not_there_is_not_asked_for_again_in_the_generation(self) -> None:
        missing = self.root / ".harness" / "policies" / "zz.override.json"  # most policy layers are not there
        self.rest()
        with self.assertRaises(FileNotFoundError):
            filecache.read_text(missing)
        with counting_stats() as seen:
            for _ in range(20):
                with self.assertRaises(FileNotFoundError):
                    filecache.read_text(missing)
        self.assertEqual(seen, [])
        from core import state

        state.atomic_write(missing, {"a": 1})  # the board's own write ends it
        self.assertIn('"a": 1', filecache.read_text(missing))

    def test_a_file_that_does_not_rest_is_checked_for_each_read(self) -> None:
        other = self.root / "notes.txt"
        other.write_text("x", encoding="utf-8")
        os.utime(other, (REST_OLD, REST_OLD))
        self.rest()
        filecache.read_text(other)
        with counting_stats() as seen:
            filecache.read_text(other)
        self.assertEqual(len(seen), 1)

    def test_a_write_of_this_process_is_read_again(self) -> None:
        from core import state

        self.rest()
        filecache.read_text(self.path)
        state.atomic_write(self.path, {"a": 3})
        self.assertIn('"a": 3', filecache.read_text(self.path))


class HostMemoRestTests(RestCase):
    def test_the_mark_of_the_host_settings_stands_for_the_generation_without_a_look_at_its_files(self) -> None:
        self.rest()
        memo = hostmemo.Memo(self.root, clock=self.clock)
        calls: List[int] = []
        self.assertEqual(memo.get(lambda: calls.append(1) or "a"), "a")
        with counting_stats() as seen:
            for _ in range(50):
                self.assertEqual(memo.get(lambda: calls.append(1) or "b"), "a")
        self.assertEqual((len(calls), seen), (1, []))
        self.policy("target", "{}", ".override")  # the harness changed a setting: the generation ends, and the files are looked at again
        treewatch.poke(self.root)
        self.assertEqual(memo.get(lambda: calls.append(1) or "c"), "c")

    def test_it_is_the_old_memo_when_nothing_rests(self) -> None:
        memo = hostmemo.Memo(self.root, clock=self.clock, max_age=60.0)
        calls: List[int] = []
        memo.get(lambda: calls.append(1) or "a")
        self.clock.now += 61
        memo.get(lambda: calls.append(1) or "b")
        self.assertEqual(len(calls), 2)


class WritersTellTests(RestCase):
    def test_a_tool_pack_ledger_write_pokes(self) -> None:
        self.rest()
        treewatch.counts["poked"] = 0
        toolpacks._write_ledger(self.root, {"packs": {}, "paths": []})  # noqa: SLF001
        self.assertEqual(treewatch.counts["poked"], 1)



if __name__ == "__main__":
    unittest.main()
