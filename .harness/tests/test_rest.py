"""1.9.2 (P3): what rarely changes rests. In the board's process (`treewatch.rest_on`) the guardrail files, the policies, the knowledge bases, the tool packs and the host's settings are looked at when the board starts, every
4 hours and when the harness itself changes them (`treewatch.poke`), not for each hook call, each policy read, each ask or each second of the Enter screen. A process that does not rest looks as it always did."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any, List
from unittest import mock

import support  # noqa: F401 - puts the engine on the path
from support import HarnessTestCase, counting_stats

import integrity
from core import config, filecache, targets, toolpacks, treewatch
from modules.task import hookserve, hostmemo

OLD = 1_000_000_000


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class RestCase(HarnessTestCase):
    def setUp(self) -> None:
        super().setUp()
        (self.root / ".harness" / "runtime").mkdir(parents=True, exist_ok=True)
        self.clock = Clock()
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
        os.utime(self.path, (OLD, OLD))

    def test_a_file_that_rests_is_checked_once_for_the_generation(self) -> None:
        self.rest()
        self.assertEqual(filecache.read_text(self.path), '{"a": 1}')
        with counting_stats() as seen:
            for _ in range(20):
                filecache.read_text(self.path)
        self.assertEqual(seen, [])
        os.utime(self.path, (OLD + 5, OLD + 5))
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
        os.utime(other, (OLD, OLD))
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
