"""`core.state.merge_changes` and `read_snapshot` (1.8.60): a tool call is judged on a snapshot of the session state and its own changes are put on the latest state under a short lock."""

from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import support  # noqa: F401 - puts the engine on the path
from core import state as state_module


def merged(latest, before, after):
    found = copy.deepcopy(latest)
    unexpected = state_module.merge_changes(found, copy.deepcopy(before), copy.deepcopy(after))
    return found, unexpected


class MergeChangesTests(unittest.TestCase):
    def test_what_the_call_did_not_change_keeps_the_latest_value(self) -> None:
        before = {"modules": {"a": {"x": 1, "y": 2}}, "active_task": "t1"}
        after = copy.deepcopy(before)
        after["modules"]["a"]["x"] = 5
        found, unexpected = merged({"modules": {"a": {"x": 1, "y": 99}}, "active_task": "t2"}, before, after)
        self.assertEqual(found, {"modules": {"a": {"x": 5, "y": 99}}, "active_task": "t2"})
        self.assertEqual(unexpected, [])

    def test_two_calls_that_set_different_marks_in_one_module_keep_both(self) -> None:
        before = {"modules": {"m": {}}}
        first = {"modules": {"m": {"one": 1}}}
        second = {"modules": {"m": {"two": 2}}}
        found, _ = merged(first, before, second)  # the first call committed already; the second merges on top
        self.assertEqual(found["modules"]["m"], {"one": 1, "two": 2})

    def test_a_list_that_only_grew_gets_the_new_items_and_no_duplicate(self) -> None:
        before = {"modules": {"m": {"items": ["a"]}}}
        mine = {"modules": {"m": {"items": ["a", "mine"]}}}
        latest = {"modules": {"m": {"items": ["a", "other", "mine"]}}}  # another call appended "other" and so did this one before
        found, _ = merged(latest, before, mine)
        self.assertEqual(found["modules"]["m"]["items"], ["a", "other", "mine"])
        found, _ = merged({"modules": {"m": {"items": ["a", "other"]}}}, before, mine)
        self.assertEqual(found["modules"]["m"]["items"], ["a", "other", "mine"])

    def test_two_calls_that_both_append_to_one_list_keep_both_items(self) -> None:
        before = {"modules": {"m": {"items": []}}}
        latest = copy.deepcopy(before)
        for item in ("x", "y"):
            state_module.merge_changes(latest, before, {"modules": {"m": {"items": [item]}}})
        self.assertEqual(latest["modules"]["m"]["items"], ["x", "y"])

    def test_a_list_with_no_counterpart_in_latest_is_set_as_a_copy(self) -> None:
        before = {"modules": {"m": {"items": ["a"]}}}
        after = {"modules": {"m": {"items": ["a", "b"]}}}
        found, _ = merged({"modules": {"m": {}}}, before, after)
        self.assertEqual(found["modules"]["m"]["items"], ["a", "b"])
        self.assertIsNot(found["modules"]["m"]["items"], after["modules"]["m"]["items"])

    def test_a_list_that_was_trimmed_or_reordered_or_changed_type_takes_the_call_value(self) -> None:
        for old, new in ((["a", "b"], ["a"]), (["a", "b"], ["b", "a"]), (["a"], "text"), ("text", ["a"]), (3, 4)):
            found, _ = merged({"modules": {"m": {"k": ["other"]}}}, {"modules": {"m": {"k": old}}}, {"modules": {"m": {"k": new}}})
            self.assertEqual(found["modules"]["m"]["k"], new, (old, new))

    def test_a_deleted_key_is_deleted_from_latest_and_a_missing_one_is_no_error(self) -> None:
        before = {"modules": {"m": {"gone": 1, "stay": 2}}}
        after = {"modules": {"m": {"stay": 2}}}
        found, _ = merged({"modules": {"m": {"gone": 7, "stay": 3, "late": 4}}}, before, after)
        self.assertEqual(found["modules"]["m"], {"stay": 3, "late": 4})
        found, _ = merged({"modules": {"m": {"stay": 3}}}, before, after)
        self.assertEqual(found["modules"]["m"], {"stay": 3})

    def test_denials_and_updated_at_are_never_copied_or_deleted(self) -> None:
        before = {"denials": {"a": 1}, "updated_at": "t0", "modules": {}}
        after = {"denials": {"a": 5, "b": 1}, "updated_at": "t9", "modules": {}}
        found, unexpected = merged({"denials": {"a": 2}, "updated_at": "t1", "modules": {}}, before, after)
        self.assertEqual((found["denials"], found["updated_at"]), ({"a": 2}, "t1"))
        self.assertEqual(unexpected, [])
        found, unexpected = merged({"denials": {"a": 2}, "updated_at": "t1", "modules": {}}, before, {"modules": {}})  # deleted by the call
        self.assertEqual((found["denials"], found["updated_at"]), ({"a": 2}, "t1"))
        self.assertEqual(unexpected, [])

    def test_nested_dicts_are_created_in_latest(self) -> None:
        before = {"modules": {}}
        after = {"modules": {"m": {"deep": {"er": {"x": 1}}}}}
        found, _ = merged({"modules": {"m": "not a dict"}}, before, after)
        self.assertEqual(found["modules"], {"m": {"deep": {"er": {"x": 1}}}})
        found, _ = merged({}, {"modules": {"m": {"d": {}}}}, {"modules": {"m": {"d": {"x": 1}}}})
        self.assertEqual(found, {"modules": {"m": {"d": {"x": 1}}}})

    def test_a_changed_top_level_key_other_than_modules_is_applied_and_reported(self) -> None:
        before = {"active_task": "a", "continuation": None, "subagents": {"active": [], "pending_prompts": []}, "modules": {}}
        after = copy.deepcopy(before)
        after["active_task"] = "b"
        after["subagents"]["pending_prompts"].append({"prompt": "p", "at": 1})
        after["admin"] = {"on": True}
        found, unexpected = merged(copy.deepcopy(before), before, after)
        self.assertEqual(sorted(unexpected), ["active_task", "admin", "subagents"])
        self.assertEqual(found, {key: value for key, value in after.items()})
        found, unexpected = merged(copy.deepcopy(before), before, {"modules": {}})  # a deleted top-level key
        self.assertEqual(sorted(unexpected), ["active_task", "continuation", "subagents"])
        self.assertEqual(found, {"modules": {}})

    def test_nothing_changed_reports_nothing_and_leaves_latest_alone(self) -> None:
        before = {"modules": {"m": {"x": 1}}, "active_task": "t"}
        latest = {"modules": {"m": {"x": 2}}, "active_task": "u", "extra": 1}
        found, unexpected = merged(latest, before, copy.deepcopy(before))
        self.assertEqual((found, unexpected), (latest, []))

    def test_latest_equal_to_before_gives_after_without_the_two_excluded_keys(self) -> None:
        before = {"schema_version": 3, "denials": {"k": 1}, "updated_at": "t0", "subagents": {"active": [{"agent_id": "a", "at": 1}], "pending_prompts": []},
                  "modules": {"m": {"keep": [1, 2], "drop": True, "n": {"a": 1}}, "old": {"x": 1}}}
        after = {"schema_version": 3, "denials": {"k": 2}, "updated_at": "t1", "subagents": {"active": [], "pending_prompts": [{"prompt": "p", "at": 2}]},
                 "modules": {"m": {"keep": [1, 2, 3], "n": {"a": 2, "b": 3}, "new": "v"}, "added": {"y": [1]}}}
        found, _ = merged(before, before, after)
        expected = copy.deepcopy(after)
        expected["denials"], expected["updated_at"] = before["denials"], before["updated_at"]
        self.assertEqual(found, expected)

    def test_the_arguments_are_not_changed_and_values_are_copies(self) -> None:
        before = {"modules": {"m": {}}}
        after = {"modules": {"m": {"d": {"x": [1]}}}}
        latest = {"modules": {"m": {}}}
        state_module.merge_changes(latest, before, after)
        latest["modules"]["m"]["d"]["x"].append(2)
        self.assertEqual(after, {"modules": {"m": {"d": {"x": [1]}}}})
        self.assertEqual(before, {"modules": {"m": {}}})


class ModuleShapeTests(unittest.TestCase):
    """The shapes the modules keep below `modules.<name>` (`Context.module_state` makes an empty dict on a read; `modules.task.relay` is booleans and a `docs` list)."""

    def test_an_empty_module_dict_created_by_one_call_and_a_mark_added_by_another_both_stay(self) -> None:
        before = {"modules": {}}
        latest = {"modules": {"gate": {"told": True}}}  # another call committed `told`
        found, unexpected = merged(latest, before, {"modules": {"gate": {}}})  # this call only read: `setdefault` made the empty dict
        self.assertEqual(found["modules"]["gate"], {"told": True})
        self.assertEqual(unexpected, [])
        found, _ = merged({"modules": {}}, before, {"modules": {"gate": {}}})
        self.assertEqual(found["modules"], {"gate": {}})

    def test_two_relay_flags_set_by_two_calls_both_stay(self) -> None:
        before = {"modules": {"task": {"relay": {}}}}
        latest = copy.deepcopy(before)
        state_module.merge_changes(latest, before, {"modules": {"task": {"relay": {"task_file": True}}}})
        state_module.merge_changes(latest, before, {"modules": {"task": {"relay": {"wrote": True}}}})
        self.assertEqual(latest["modules"]["task"]["relay"], {"task_file": True, "wrote": True})

    def test_relay_docs_grown_by_two_calls_keep_both_entries_without_a_duplicate(self) -> None:
        before = {"modules": {"task": {"relay": {"docs": ["a.md"]}}}}
        latest = copy.deepcopy(before)
        for entry in ("b.md", "c.md", "b.md"):
            state_module.merge_changes(latest, before, {"modules": {"task": {"relay": {"docs": ["a.md", entry]}}}})
        self.assertEqual(latest["modules"]["task"]["relay"]["docs"], ["a.md", "b.md", "c.md"])

    def test_ask_since_deleted_by_a_call_is_deleted_and_the_other_marks_stay(self) -> None:
        before = {"modules": {"task": {"ask_since": 5.0, "other": 1}}}
        after = {"modules": {"task": {"other": 1}}}
        found, _ = merged({"modules": {"task": {"ask_since": 5.0, "other": 2, "late": 3}}}, before, after)
        self.assertEqual(found["modules"]["task"], {"other": 2, "late": 3})


class ReadSnapshotTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="statemerge-"))
        self.addCleanup(__import__("shutil").rmtree, self.dir, True)
        self.path = self.dir / "s.json"

    def good(self) -> dict:
        return state_module.new_state("vscode", "s")

    def test_a_missing_file_is_a_new_state(self) -> None:
        self.assertEqual(state_module.read_snapshot(self.path, "vscode", "s")["session_id"], "s")

    def test_a_file_is_read(self) -> None:
        state_module.atomic_write(self.path, dict(self.good(), active_task="t"))
        self.assertEqual(state_module.read_snapshot(self.path, "vscode", "s")["active_task"], "t")

    def test_a_moment_of_failure_is_tried_again_and_a_lasting_one_raises(self) -> None:
        state_module.atomic_write(self.path, self.good())
        real = state_module.read_state
        calls = []

        def flaky(*args):
            calls.append(1)
            if len(calls) < 3:
                raise PermissionError("busy")
            return real(*args)

        with mock.patch.object(state_module, "read_state", flaky), mock.patch.object(state_module, "SNAPSHOT_PAUSE_SECONDS", 0):
            self.assertEqual(state_module.read_snapshot(self.path, "vscode", "s")["session_id"], "s")
        self.assertEqual(len(calls), 3)
        self.path.write_text("{not json", encoding="utf-8")
        with mock.patch.object(state_module, "SNAPSHOT_PAUSE_SECONDS", 0):
            with self.assertRaises(json.JSONDecodeError):
                state_module.read_snapshot(self.path, "vscode", "s")

    def test_a_state_of_another_session_raises_at_once(self) -> None:
        state_module.atomic_write(self.path, self.good())
        with mock.patch.object(state_module.time, "sleep", side_effect=AssertionError("tried again")):
            with self.assertRaises(ValueError):
                state_module.read_snapshot(self.path, "vscode", "other")


if __name__ == "__main__":
    unittest.main()
