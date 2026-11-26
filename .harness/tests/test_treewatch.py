"""The two checks that do not walk the folders when nothing changed (hook concurrency, C1): `integrity.changes` / `integrity.status` (are the guardrail files what the person accepted?) and `hookserve.differs` (is the code on
disk the code this process loaded?). Both use `core/treewatch.py`: in a process with the memory on, a call stats the files and folders the last full walk saw and lists no folder when all are the same.

The one rule: for every kind of change, the answer with the memory is the answer of a full walk done fresh (the memory switched off), for both callers. And when nothing changed, the second ask lists 0 folders and opens 0 files.
"""

from __future__ import annotations

import builtins
import io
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

import integrity
from core import treewatch
from modules.task import hookserve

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


if __name__ == "__main__":
    unittest.main()
