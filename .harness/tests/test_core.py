"""core/: schema, config merge, decision merge, state lock, subagent tracking."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import support  # noqa: F401  (puts the engine on sys.path)
from support import ENGINE
from core import config, schema, state
from core.events import Decision, HookEvent, merge


class SchemaTests(unittest.TestCase):
    SCHEMA = {
        "type": "object",
        "required": ["name", "kind"],
        "properties": {
            "name": {"type": "string"},
            "kind": {"type": "string", "enum": ["a", "b"]},
            "count": {"type": "integer", "minimum": 0},
            "tags": {"type": "array", "items": {"type": "string"}},
            "maybe": {"type": ["string", "null"]},
        },
    }

    def test_valid_value_has_no_errors(self) -> None:
        self.assertEqual(schema.validate({"name": "x", "kind": "a", "count": 0, "tags": ["t"], "maybe": None}, self.SCHEMA), [])

    def test_reports_type_required_enum_minimum_and_items(self) -> None:
        errors = schema.validate({"kind": "z", "count": -1, "tags": [1]}, self.SCHEMA)
        text = " | ".join(errors)
        self.assertIn("missing required key 'name'", text)
        self.assertIn("'z' is not one of", text)
        self.assertIn("below 0", text)
        self.assertIn("$.tags[0]", text)

    def test_bool_is_not_an_integer(self) -> None:
        self.assertTrue(schema.validate({"name": "x", "kind": "a", "count": True}, self.SCHEMA))

    def test_check_raises_value_error(self) -> None:
        with self.assertRaises(ValueError):
            schema.check([], self.SCHEMA, "thing")


class CommandNameTests(unittest.TestCase):
    def test_windows_uses_python_and_the_others_python3(self) -> None:
        from core import paths

        self.assertEqual(paths.cli_command(windows=True), "harness")  # the short command on every system (M9-5)
        self.assertEqual(paths.cli_command(windows=False), "harness")

    def test_the_default_follows_the_system(self) -> None:
        import os
        from core import paths

        self.assertEqual(paths.python_command(), "python" if os.name == "nt" else "python3")


class ConfigTests(unittest.TestCase):
    def test_deep_merge_replaces_leaves_and_keeps_the_rest(self) -> None:
        base = {"a": {"x": 1, "y": 2}, "b": [1, 2], "c": 3}
        override = {"a": {"y": 9}, "b": [7], "d": 4}
        self.assertEqual(config.deep_merge(base, override), {"a": {"x": 1, "y": 9}, "b": [7], "c": 3, "d": 4})
        self.assertEqual(base["a"]["y"], 2)  # the base is not changed

    def test_a_plus_key_appends_to_the_default_array(self) -> None:
        base = {"a": {"rules": [1, 2]}, "b": [1]}
        merged = config.deep_merge(base, {"a": {"rules+": [3]}, "b+": [2, 3]})
        self.assertEqual(merged, {"a": {"rules": [1, 2, 3]}, "b": [1, 2, 3]})
        self.assertEqual(base["b"], [1])

    def test_a_plus_key_with_no_default_array_starts_one(self) -> None:
        self.assertEqual(config.deep_merge({"a": 1}, {"new+": [1]}), {"a": 1, "new": [1]})
        self.assertEqual(config.deep_merge({"a": 1}, {"sub": {"new+": [1]}}), {"a": 1, "sub": {"new": [1]}})

    def test_replace_and_append_of_the_same_key_replace_first(self) -> None:
        self.assertEqual(config.deep_merge({"b": [1, 2]}, {"b+": [9], "b": [5]}), {"b": [5, 9]})

    def test_a_plus_key_on_something_that_is_not_an_array_is_an_error(self) -> None:
        for base, override in (({"a": 1}, {"a+": [1]}), ({"a": [1]}, {"a+": 2}), ({"a": {"x": 1}}, {"a+": [1]})):
            with self.assertRaises(config.OverrideError):
                config.deep_merge(base, override)

    def test_changes_say_how_each_value_came_from_the_override(self) -> None:
        base = {"a": {"x": 1, "rules": [1, 2]}, "b": [1], "c": 3}
        override = {"a": {"x": 5, "rules+": [3]}, "b": [7, 8], "d": 1}
        self.assertEqual(
            config.changes(base, override),
            [("a.x", "replaced", 0), ("a.rules", "appended", 1), ("b", "replaced", 1), ("d", "added", 0)],
        )

    def test_load_policy_applies_the_override_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            policies = Path(directory) / ".harness" / "policies"
            policies.mkdir(parents=True)
            (policies / "demo.json").write_text(json.dumps({"n": 1, "m": {"a": 1, "b": 2}}), encoding="utf-8")
            self.assertEqual(config.load_policy(Path(directory), "demo"), {"n": 1, "m": {"a": 1, "b": 2}})
            (policies / "demo.override.json").write_text(json.dumps({"m": {"b": 5}}), encoding="utf-8")
            self.assertEqual(config.load_policy(Path(directory), "demo"), {"n": 1, "m": {"a": 1, "b": 5}})

    def test_a_bom_at_the_start_of_a_json_file_is_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bom.json"
            path.write_bytes(b"\xef\xbb\xbf" + json.dumps({"ok": True}).encode())
            self.assertEqual(config.read_json(path), {"ok": True})


class DecisionTests(unittest.TestCase):
    def test_deny_beats_ask_beats_allow(self) -> None:
        merged = merge([Decision(permission="allow"), Decision(permission="deny", reason="no"), Decision(permission="ask", reason="hm")])
        self.assertEqual(merged.permission, "deny")
        self.assertEqual(merged.reason, "no")
        self.assertEqual(merge([Decision(permission="allow"), Decision(permission="ask", reason="hm")]).permission, "ask")

    def test_contexts_join_in_order_and_none_is_ignored(self) -> None:
        merged = merge([Decision(context="one"), None, Decision(context="two")])
        self.assertEqual(merged.context, "one\n\ntwo")

    def test_one_block_is_enough(self) -> None:
        merged = merge([Decision(), Decision(block=True, reason="verify first")])
        self.assertTrue(merged.block)
        self.assertEqual(merged.reason, "verify first")

    def test_nothing_in_nothing_out(self) -> None:
        self.assertTrue(merge([]).is_empty())
        self.assertTrue(merge([None, Decision()]).is_empty())


class StateTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self.root = Path(self._temporary.name)

    def event(self, name: str, **fields: object) -> HookEvent:
        return HookEvent(surface="vscode", event=name, session_id="s", **fields)

    def test_state_round_trip_and_validation(self) -> None:
        state.update_state(self.root, "vscode", "s", lambda data: data.update(active_task=".workspace/sandbox/tasks/x"))
        path = state.state_path(self.root, "vscode", "s")
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["active_task"], ".workspace/sandbox/tasks/x")
        data = json.loads(path.read_text(encoding="utf-8"))
        data["subagents"] = "broken"
        path.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(ValueError):
            state.read_state(path, "vscode", "s")

    def test_state_of_another_session_is_rejected(self) -> None:
        state.update_state(self.root, "vscode", "a.b", lambda data: None)
        path = state.state_path(self.root, "vscode", "a.b")
        with self.assertRaises(ValueError):
            state.read_state(path, "vscode", "other")

    def test_a_failed_block_does_not_write_the_state(self) -> None:
        state.update_state(self.root, "vscode", "s", lambda data: data.update(level=2))

        def broken(data: dict) -> None:
            data["level"] = 1
            raise RuntimeError("boom")

        with self.assertRaises(RuntimeError):
            state.update_state(self.root, "vscode", "s", broken)
        path = state.state_path(self.root, "vscode", "s")
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["level"], 2)
        self.assertFalse(path.with_suffix(".json.lock").exists())  # the lock is released

    def test_unsafe_session_ids_are_made_safe(self) -> None:
        self.assertEqual(state.safe_session_id("a/b\\c"), "a_b_c")
        self.assertTrue(state.safe_session_id("..").startswith("session-"))
        with self.assertRaises(ValueError):
            state.safe_session_id("")

    # --- I-9: a lock is freed when its holder ends, and never taken from a live holder (1.8.1) --------------

    def _hold_in_child(self, path: Path, ready: Path) -> "subprocess.Popen[bytes]":
        code = ("import sys, time; from pathlib import Path; sys.path.insert(0, sys.argv[1]); from core import state\n"
                "with state.state_lock(Path(sys.argv[2])):\n    Path(sys.argv[3]).write_text('held')\n    time.sleep(60)\n")
        child = subprocess.Popen([sys.executable, "-c", code, str(ENGINE), str(path), str(ready)])
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        deadline = time.monotonic() + 20
        while not ready.exists():
            self.assertLess(time.monotonic(), deadline, "the child never took the lock")
            time.sleep(0.02)
        return child

    def test_a_lock_held_by_a_killed_process_is_free_at_once(self) -> None:
        path = state.state_path(self.root, "vscode", "s")
        child = self._hold_in_child(path, self.root / "ready")
        child.kill()
        child.wait()
        started = time.monotonic()
        state.update_state(self.root, "vscode", "s", lambda data: data.update(level=2))
        self.assertLess(time.monotonic() - started, 2.0)

    def test_a_live_holder_is_waited_for_until_the_timeout_however_long_it_holds(self) -> None:
        path = state.state_path(self.root, "vscode", "s")
        self._hold_in_child(path, self.root / "ready")
        original = state.SESSION_LOCK_SECONDS
        state.SESSION_LOCK_SECONDS = 0.3
        self.addCleanup(setattr, state, "SESSION_LOCK_SECONDS", original)
        with self.assertRaises(TimeoutError):
            state.update_state(self.root, "vscode", "s", lambda data: None)

    def test_a_lock_in_the_same_process_is_exclusive_and_leaves_no_file_next_to_the_data(self) -> None:
        path = state.state_path(self.root, "vscode", "s")
        original = state.LOCK_TIMEOUT_SECONDS
        state.LOCK_TIMEOUT_SECONDS = 0.2
        self.addCleanup(setattr, state, "LOCK_TIMEOUT_SECONDS", original)
        with state.state_lock(path):
            with self.assertRaises(TimeoutError):
                with state.state_lock(path):
                    pass
        with state.state_lock(path):  # freed on leaving
            pass
        self.assertEqual([item.name for item in path.parent.iterdir() if "lock" in item.name], [])
        self.assertNotEqual(state.lock_file(path), state.lock_file(path.with_name("t.json")))

    def test_the_lock_waits_longer_than_a_slow_hook_and_less_than_the_hook_timeout(self) -> None:
        import hookclient
        import hookdeadline

        self.assertGreaterEqual(state.LOCK_TIMEOUT_SECONDS, 15)
        self.assertLessEqual(state.LOCK_TIMEOUT_SECONDS, hookdeadline.LIMIT - 5)

        self.assertEqual(state.SESSION_LOCK_SECONDS, 120.0)  # (hook concurrency) the lock of a session is waited for as long as a hook process keeps for its own judgment, and far under the deadline of the hook
        self.assertGreater(state.SESSION_LOCK_SECONDS, state.LOCK_TIMEOUT_SECONDS)
        self.assertLessEqual(state.SESSION_LOCK_SECONDS, hookclient.LOCAL)
        self.assertLess(state.SESSION_LOCK_SECONDS, hookdeadline.LIMIT - hookdeadline.MARGIN)
        self.assertEqual(state.HOOK_LOCK_SECONDS, state.SESSION_LOCK_SECONDS)
        self.assertLess(state.SESSION_LOCK_SECONDS + state.HOOK_LOCK_SECONDS, hookdeadline.LIMIT - hookdeadline.MARGIN)  # a call that waits for both still answers before its own deadline

    def test_inside_a_hook_judgment_a_lock_is_waited_for_longer_and_only_in_that_thread(self) -> None:
        import threading

        self.assertEqual(state.lock_wait(), state.LOCK_TIMEOUT_SECONDS)
        self.assertEqual(state.lock_wait(3.0), 3.0)
        seen = {}
        with state.hook_waits():
            self.assertEqual(state.lock_wait(), state.HOOK_LOCK_SECONDS)
            self.assertEqual(state.lock_wait(3.0), 3.0)  # a caller's own wait is kept
            thread = threading.Thread(target=lambda: seen.update(other=state.lock_wait()))  # a page of the board, served by another thread of the same process
            thread.start()
            thread.join()
            with state.hook_waits():
                pass
            self.assertEqual(state.lock_wait(), state.HOOK_LOCK_SECONDS)  # a nested block does not end the outer one
        self.assertEqual(seen["other"], state.LOCK_TIMEOUT_SECONDS)
        self.assertEqual(state.lock_wait(), state.LOCK_TIMEOUT_SECONDS)
        with self.assertRaises(RuntimeError):
            with state.hook_waits():
                raise RuntimeError("x")
        self.assertEqual(state.lock_wait(), state.LOCK_TIMEOUT_SECONDS)

    def test_a_lock_held_by_another_is_waited_for_by_a_hook_judgment_past_the_wait_of_a_page(self) -> None:
        import threading

        path = self.root / "approvals.json"
        original = (state.LOCK_TIMEOUT_SECONDS, state.HOOK_LOCK_SECONDS)
        state.LOCK_TIMEOUT_SECONDS, state.HOOK_LOCK_SECONDS = 0.2, 5.0
        self.addCleanup(lambda: (setattr(state, "LOCK_TIMEOUT_SECONDS", original[0]), setattr(state, "HOOK_LOCK_SECONDS", original[1])))
        held, free = threading.Event(), threading.Event()

        def holder():
            with state.state_lock(path):
                held.set()
                free.wait(5)

        thread = threading.Thread(target=holder)
        thread.start()
        self.assertTrue(held.wait(5))
        with self.assertRaises(TimeoutError):  # a page: 0.2 s
            with state.state_lock(path):
                pass
        threading.Timer(0.6, free.set).start()
        with state.hook_waits():  # a hook judgment waits past the 0.2 s and gets it
            with state.state_lock(path):
                pass
        thread.join()

    # --- subagent tracking --------------------------------------------------------------------

    def test_a_prompt_in_the_parent_session_is_the_user_even_when_it_repeats_a_call_message(self) -> None:
        # A subagent runs in a session of its own, so its call message never arrives here as a prompt.
        data = state.new_state("vscode", "s")
        call = self.event("PreToolUse", tool_kind="subagent", subagent_prompt="  read the file  ", subagent_target="reviewer")
        state.track_after(data, call, Decision())
        self.assertEqual([item["prompt"] for item in data["subagents"]["pending_prompts"]], ["  read the file  "])
        prompt = self.event("UserPromptSubmit", prompt="read the file")
        state.track_before(data, prompt)
        self.assertFalse(prompt.from_subagent)

    def test_a_denied_subagent_call_leaves_no_pending_prompt(self) -> None:
        data = state.new_state("vscode", "s")
        call = self.event("PreToolUse", tool_kind="subagent", subagent_prompt="hello")
        state.track_after(data, call, Decision(permission="deny", reason="no"))
        self.assertEqual(data["subagents"]["pending_prompts"], [])

    def test_a_start_waits_for_its_child_session_and_a_stop_removes_it_by_agent_name(self) -> None:
        data = state.new_state("vscode", "s")
        state.track_before(data, self.event("SubagentStart", agent_type="reviewer"))
        entry = data["subagents"]["active"][0]
        self.assertEqual((entry["agent_type"], entry["awaiting_child"]), ("reviewer", True))
        inside = self.event("UserPromptSubmit", prompt="anything")
        state.track_before(data, inside)
        self.assertFalse(inside.from_subagent)  # the user can write while a subagent runs
        state.track_before(data, self.event("SubagentStop", agent_id="child-session", agent_type="reviewer"))
        self.assertEqual(data["subagents"]["active"], [])

    def claim(self, root: Path, prompt: str, session: str, agent_id: str = "", parent: str = "") -> Any:
        event = self.event("UserPromptSubmit", prompt=prompt)
        event.session_id, event.agent_id, event.parent_agent_id = session, agent_id, parent
        return state.claim_child(root, "vscode", event)

    def parent_state(self, root: Path, name: str, task: str, *entries: Any) -> Path:
        data = state.new_state("vscode", name)
        data["active_task"] = task
        data["subagents"]["pending_prompts"].append({"prompt": "read the file", "agent": "reviewer", "at": time.time()})
        for copilot_id, age in entries:
            data["subagents"]["active"].append({"agent_id": f"reviewer@{age}", "agent_type": "reviewer", "at": time.time() - age, "awaiting_child": True, **({"copilot_id": copilot_id} if copilot_id else {})})
        path = state.state_path(root, "vscode", name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def test_a_subagent_is_linked_by_the_ids_copilot_gives_and_never_by_the_time(self) -> None:
        """(2026-12-25) Its first prompt names its own id and its parent. However late it comes, and whatever other chat has just started a subagent, it gets the task of its own parent."""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            mine = self.parent_state(root, "p1", "tasks/one", ("kid-a", 900), ("kid-b", 900))
            self.parent_state(root, "p2", "tasks/two", ("kid-c", 0))
            self.assertEqual(self.claim(root, "read the file", "kid-b", "kid-b", "p1"), {"parent_session_id": "p1", "active_task": "tasks/one"})
            entries = json.loads(mine.read_text(encoding="utf-8"))["subagents"]["active"]
            self.assertEqual([(item["awaiting_child"], item.get("child_session_id")) for item in entries], [(True, None), (False, "kid-b")])
            self.assertIsNone(self.claim(root, "read the file", "my-chat"))  # a chat the person opens in that moment, even with the same words
            self.parent_state(root, "p1", "tasks/one")  # the parent stopped first and its list is empty: a subagent in the background runs on
            self.assertEqual(self.claim(root, "x", "kid-a", "kid-a", "p1"), {"parent_session_id": "p1", "active_task": "tasks/one"})
            self.assertEqual(self.claim(root, "x", "kid-c", "kid-c"), {"parent_session_id": "p2", "active_task": "tasks/two"})  # its id only
            self.assertIsNone(self.claim(root, "read the file", "kid-d", "kid-d", "no-such-chat"))
            mine.write_text("{", encoding="utf-8")
            self.assertIsNone(self.claim(root, "read the file", "kid-a", "kid-a", "p1"))

    def test_a_copilot_that_gives_no_id_is_guessed_as_before(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for age, linked in ((5, True), (15, False)):
                self.parent_state(root, "p1", "tasks/one", ("", age))
                self.assertEqual(bool(self.claim(root, "read the file", "kid")), linked, age)

    def test_a_stop_takes_the_entry_of_its_own_id(self) -> None:
        data = state.new_state("vscode", "s")
        for name in ("kid-a", "kid-b"):
            state.track_before(data, self.event("SubagentStart", agent_type="reviewer", agent_id=name))
        state.track_before(data, self.event("SubagentStop", agent_type="reviewer", agent_id="kid-b"))
        self.assertEqual([item["copilot_id"] for item in data["subagents"]["active"]], ["kid-a"])
        state.track_before(data, self.event("SubagentStop", agent_type="reviewer", agent_id="kid-x"))  # not one of these
        self.assertEqual(len(data["subagents"]["active"]), 1)

    def test_a_stop_removes_one_entry_per_call(self) -> None:
        data = state.new_state("vscode", "s")
        state.track_before(data, self.event("SubagentStart", agent_type="reviewer"))
        state.track_before(data, self.event("SubagentStart", agent_type="reviewer"))
        state.track_before(data, self.event("SubagentStop", agent_type="reviewer"))
        self.assertEqual(len(data["subagents"]["active"]), 1)

    def test_a_prompt_in_a_subagent_session_is_never_the_user(self) -> None:
        data = state.new_state("vscode", "child")
        data["parent_session_id"] = "s"
        prompt = self.event("UserPromptSubmit", prompt="the reason of a SubagentStop block")
        state.track_before(data, prompt)
        self.assertTrue(prompt.from_subagent)

    def test_main_stop_and_session_start_clear_the_running_subagents(self) -> None:
        for closing in ("Stop", "SessionStart"):
            data = state.new_state("vscode", "s")
            state.track_before(data, self.event("SubagentStart", agent_type="lost"))
            state.track_before(data, self.event(closing))
            self.assertEqual(data["subagents"]["active"], [], closing)

    def test_stale_window_and_pending_entries_expire(self) -> None:
        data = state.new_state("vscode", "s")
        data["subagents"]["active"].append({"agent_id": "old", "agent_type": "", "at": time.time() - 3600})
        data["subagents"]["pending_prompts"].append({"prompt": "old", "agent": "", "at": time.time() - 3600})
        prompt = self.event("UserPromptSubmit", prompt="old")
        state.track_before(data, prompt)
        self.assertFalse(prompt.from_subagent)
        self.assertEqual(data["subagents"]["active"], [])

    def test_pending_prompts_are_capped(self) -> None:
        data = state.new_state("vscode", "s")
        for index in range(state.PENDING_PROMPT_MAX + 5):
            state.track_after(data, self.event("PreToolUse", tool_kind="subagent", subagent_prompt=f"p{index}"), Decision())
        self.assertEqual(len(data["subagents"]["pending_prompts"]), state.PENDING_PROMPT_MAX)
        self.assertEqual(data["subagents"]["pending_prompts"][-1]["prompt"], f"p{state.PENDING_PROMPT_MAX + 4}")


if __name__ == "__main__":
    unittest.main()
