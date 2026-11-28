"""`core.state.merge_changes` and `read_snapshot` (hook concurrency): a tool call is judged on a snapshot of the session state and its own changes are put on the latest state under a short lock."""

from __future__ import annotations

import copy
import json
import tempfile
import time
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

    def test_a_file_that_cannot_be_opened_is_tried_for_as_long_as_a_writer_tries_and_then_is_busy(self) -> None:
        """The reader gave up after 5 tries (0.25 s) while the writer tried to replace the file for 5 s: 12 refused opens in a row are still a moment's fault."""
        real, calls = state_module.read_state, []

        def flaky(*args):
            calls.append(1)
            if len(calls) <= 12:
                raise PermissionError(13, "the file is in use")
            return real(*args)

        with mock.patch.object(state_module, "read_state", flaky), mock.patch.object(state_module, "SNAPSHOT_PAUSE_SECONDS", 0):
            self.assertEqual(state_module.read_snapshot(self.path, "vscode", "s")["session_id"], "s")
        self.assertEqual(len(calls), 13)
        self.assertEqual(state_module.SNAPSHOT_RETRY_SECONDS, state_module.REPLACE_RETRY_SECONDS)
        with mock.patch.object(state_module, "read_state", side_effect=PermissionError(13, "the file is in use")), mock.patch.object(state_module, "SNAPSHOT_PAUSE_SECONDS", 0.001), mock.patch.object(state_module, "SNAPSHOT_RETRY_SECONDS", 0.02):
            with self.assertRaises(TimeoutError):
                state_module.read_snapshot(self.path, "vscode", "s")

    def test_a_state_of_another_session_raises_at_once(self) -> None:
        state_module.atomic_write(self.path, self.good())
        with mock.patch.object(state_module.time, "sleep", side_effect=AssertionError("tried again")):
            with self.assertRaises(ValueError):
                state_module.read_snapshot(self.path, "vscode", "other")


class BothMadeItTests(unittest.TestCase):
    """(review 2026-11-27) Two calls of one batch that each made the same key (it was in neither snapshot): the second commit must not take away what the first put there."""

    def commit(self, latest, after, before=None):
        state_module.merge_changes(latest, before if before is not None else {"modules": {}}, after)
        return latest

    def test_a_list_both_calls_made_keeps_the_items_of_both(self) -> None:
        latest = {"modules": {}}
        self.commit(latest, {"modules": {"gate": {"told": ["x"]}}})
        self.commit(latest, {"modules": {"gate": {"told": ["y"]}}})
        self.assertEqual(latest["modules"]["gate"]["told"], ["x", "y"])

    def test_an_empty_list_made_by_one_call_does_not_wipe_the_items_of_another(self) -> None:
        latest = {"modules": {}}
        self.commit(latest, {"modules": {"gate": {"told": ["x"]}}})
        self.commit(latest, {"modules": {"gate": {"told": []}}})
        self.assertEqual(latest["modules"]["gate"]["told"], ["x"])

    def test_the_documents_of_a_prompt_written_by_two_calls_are_both_kept(self) -> None:
        latest = {"modules": {"task": {}}}
        before = {"modules": {"task": {}}}
        self.commit(latest, {"modules": {"task": {"relay": {"wrote": True, "task_file": False, "reminded": False, "docs": ["req"]}}}}, before)
        self.commit(latest, {"modules": {"task": {"relay": {"wrote": True, "task_file": False, "reminded": False, "docs": ["plan"]}}}}, before)
        self.assertEqual(latest["modules"]["task"]["relay"]["docs"], ["req", "plan"])

    def test_a_mark_one_call_set_in_a_dict_both_made_is_not_taken_back_by_the_default_of_the_other(self) -> None:
        latest = {"modules": {"task": {}}}
        before = {"modules": {"task": {}}}
        self.commit(latest, {"modules": {"task": {"relay": {"wrote": True, "task_file": True, "reminded": False}}}}, before)
        self.commit(latest, {"modules": {"task": {"relay": {"wrote": True, "task_file": False, "reminded": False}}}}, before)
        self.assertEqual(latest["modules"]["task"]["relay"], {"wrote": True, "task_file": True, "reminded": False})

    def test_a_value_a_call_changed_in_a_dict_that_was_there_still_wins_when_it_is_false(self) -> None:
        """The rule above is only for a dict the call made: a mark that was on in the snapshot and that the call switched off is switched off."""
        before = {"modules": {"task": {"relay": {"wrote": True, "reminded": True}}}}
        latest = copy.deepcopy(before)
        self.commit(latest, {"modules": {"task": {"relay": {"wrote": True, "reminded": False}}}}, before)
        self.assertEqual(latest["modules"]["task"]["relay"], {"wrote": True, "reminded": False})


class SentAtTests(unittest.TestCase):
    """(hook concurrency) The two short windows of the session state (the prompt that answers a held Stop; the transformed prompt that follows a prompt) are counted to when Copilot sent the event, not to when its hook is judged."""

    def event(self, name: str, stamp, **fields):
        from adapters import detect

        data = dict(support.payload(name, "s-sent", **fields), timestamp=stamp)
        return detect(data).parse(data)

    def test_the_time_copilot_sent_the_call_is_read_in_its_three_shapes_and_doubt_is_now(self) -> None:
        now = 1_800_000_000.0
        iso = "2027-01-15T07:59:30.000Z"  # 30 s before `now`
        self.assertAlmostEqual(state_module.sent_at(self.event("UserPromptSubmit", iso, prompt="x"), now), now - 30, places=3)
        self.assertAlmostEqual(state_module.sent_at(self.event("UserPromptSubmit", (now - 5) * 1000, prompt="x"), now), now - 5, places=3)
        self.assertAlmostEqual(state_module.sent_at(self.event("UserPromptSubmit", str(int((now - 7) * 1000)), prompt="x"), now), now - 7, places=3)
        for doubt in (None, "", "yesterday", True, now + 60, "2026-01-01T00:00:00.000Z", []):
            self.assertEqual(state_module.sent_at(self.event("UserPromptSubmit", doubt, prompt="x"), now), now, doubt)

    def held(self, ago: float):
        state = state_module.new_state("vscode", "s-sent")
        state["continuation"] = {"prompt": "Update TASK.md before you stop.", "at": time.time() - ago}
        return state

    def stamp(self, ago: float) -> str:
        from datetime import datetime, timezone

        return datetime.fromtimestamp(time.time() - ago, timezone.utc).isoformat().replace("+00:00", "Z")

    def test_the_prompt_that_answers_a_held_stop_is_known_when_its_hook_is_judged_minutes_later(self) -> None:
        """The Stop was held 300 s ago; Copilot sent the reason back 2 s after that; the hook of that prompt is judged only now (a busy computer). It is the harness's own prompt."""
        state = self.held(300)
        event = self.event("UserPromptSubmit", self.stamp(298), prompt="Update TASK.md before you stop.")
        state_module.track_before(state, event)
        self.assertTrue(event.continuation)
        self.assertIsNone(state["continuation"])

    def test_a_short_prompt_the_person_types_minutes_after_a_held_stop_is_theirs(self) -> None:
        """Sent 200 s after the Stop was held (over the 120 s window), with words that are in the reason: not the harness's own prompt, and the count of refusals starts again as for any prompt of the person."""
        state = self.held(210)
        state["denials"] = {"abc": 2}
        event = self.event("UserPromptSubmit", self.stamp(10), prompt="Update TASK.md")
        state_module.track_before(state, event)
        self.assertFalse(event.continuation)
        self.assertEqual(state["denials"], {})

    def test_the_limits_are_two_minutes_again(self) -> None:
        self.assertEqual((state_module.CONTINUATION_TTL_SECONDS, state_module.PROMPT_CONTEXT_TTL_SECONDS), (120.0, 120.0))


if __name__ == "__main__":
    unittest.main()
