"""Hook speed: which tools the post hook was started for (`core/postmatch.py`).

Under the command hooks the `matcher` of the PostToolUse entry started the post hook only for the tools something is done after; the extension has none (stage 2 of the hook extension). The expression is still derived from
adapters/tool_kinds.json, because the log of an older session has a PreToolUse row and no end row for a tool outside it: nothing that reads the log may show such a call as running or fail on it."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict
from unittest import mock

import support  # noqa: F401 - the engine on sys.path
from support import REPO, make_root

import doctor
from core import copilot_events, kbreads, messages, postmatch
from core.registry import load_registry
from modules.task import health, tasktrace, taskinsight

KINDS = REPO / ".harness" / "engine" / "adapters" / "tool_kinds.json"
POST_KINDS = ("read", "edit", "create", "terminal", "search", "subagent", "ask")
# What the code does after a call, by kind (the table of the consumers; a test below keeps each constant in the code inside `post_kinds`).
SKIPPED = ("WebFetch", "web_fetch", "skill", "rename_chat", "tool_search_tool", "task_complete", "read_agent", "list_bash", "read_bash", "faketracker-get_ticket", "openBrowserPage", "view_image")


class MatcherTests(unittest.TestCase):
    def test_the_matcher_is_what_tool_kinds_json_gives(self) -> None:
        data = json.loads(KINDS.read_text(encoding="utf-8-sig"))
        self.assertEqual(postmatch.matcher(), postmatch.matcher(data))

    def test_no_command_hook_file_is_left_to_carry_it(self) -> None:
        self.assertFalse((REPO / ".github" / "hooks").exists())

    def test_the_matcher_is_anchored_and_compiles(self) -> None:
        text = postmatch.matcher()
        self.assertTrue(text.startswith("^(?:") and text.endswith(")$"))
        pattern = re.compile(text)
        self.assertFalse(pattern.search("preview"))  # `view` does not match a longer name
        self.assertFalse(pattern.search("Reader"))
        self.assertFalse(pattern.search(""))
        self.assertFalse(pattern.search("Bash\nrm"))

    def test_every_name_of_a_kind_something_is_done_after_is_in_it(self) -> None:
        data = json.loads(KINDS.read_text(encoding="utf-8-sig"))
        body = data["surfaces"]["vscode"]
        self.assertEqual(tuple(body["post_kinds"]), POST_KINDS)
        pattern = re.compile(postmatch.matcher())
        for table in ("tools", "copilot_names"):
            for name, kind in body[table].items():
                self.assertEqual(bool(pattern.search(name)), kind in POST_KINDS, (table, name, kind))

    def test_the_names_the_hook_payload_and_copilot_use_for_the_calls_that_need_a_post_hook_are_in_it(self) -> None:
        # payload names (the log of a Mac) and Copilot's own (`toolName` of its record), recorded 2026-11-25
        for name in ("Bash", "Edit", "Read", "Write", "AskUserQuestion", "Grep", "Agent", "Glob", "bash", "view", "edit", "create", "apply_patch", "task", "ask_user", "rg", "glob", "grep", "read_file", "create_file", "run_in_terminal"):
            self.assertTrue(postmatch.matches(name), name)
        for name in SKIPPED:
            self.assertFalse(postmatch.matches(name), name)

    def test_what_the_code_does_after_a_call_is_for_kinds_in_post_kinds(self) -> None:
        kinds = set(postmatch.kinds())
        self.assertLessEqual(set(kbreads.READ_KINDS), kinds)  # the knowledge base reads
        self.assertLessEqual(set(health.EDIT_KINDS), kinds)  # a file changed, for the health of a task
        self.assertLessEqual({"edit", "create", "subagent", "ask", "terminal"}, kinds)  # task: the writes, the reviewer's verdict, the question's return; gate: what a command printed (reach)

    def test_the_printed_matcher_is_the_one_of_the_module(self) -> None:
        printed = subprocess.run([sys.executable, str(REPO / ".harness" / "engine" / "core" / "postmatch.py")], capture_output=True, text=True, check=True).stdout.strip()
        self.assertEqual(printed, postmatch.matcher())

    def test_a_tool_kinds_file_that_cannot_be_read_makes_no_claim(self) -> None:
        with mock.patch.dict(postmatch._cache, clear=True), mock.patch.object(postmatch, "tool_kinds_path", return_value=Path("/nonexistent/tool_kinds.json")):
            self.assertTrue(postmatch.matches("skill"))  # no claim that a call has no end row
        self.assertFalse(postmatch.matches("skill"))
        self.assertFalse(postmatch.matches(""))


class DoctorTests(unittest.TestCase):
    def test_the_checks_of_the_command_hook_matcher_are_gone(self) -> None:
        self.assertNotIn("hook_matcher", doctor.STEPS)
        self.assertFalse(hasattr(doctor, "check_post_matcher"))
        for language in ("en", "zh"):
            self.assertFalse([key for key in messages.table(language) if key.startswith("doctor.hookcfg.matcher_") or key == "doctor.hook.post_unmatched"])


class NoPostRowTests(unittest.TestCase):
    """A call outside the matcher has a PreToolUse row and no end row."""

    def pre(self, name: str, kind: str, second: int, **more: Any) -> Dict[str, Any]:
        return dict({"at": f"2026-11-25T10:00:{second:02d}.000Z", "event": "PreToolUse", "tool_name": name, "tool_kind": kind, "decision": "allow"}, **more)

    def post(self, name: str, kind: str, second: int, event: str = "PostToolUse", **more: Any) -> Dict[str, Any]:
        return dict({"at": f"2026-11-25T10:00:{second:02d}.000Z", "event": event, "tool_name": name, "tool_kind": kind}, **more)

    def test_a_call_with_no_end_row_that_the_matcher_does_not_start_is_done_not_running(self) -> None:
        rows = [self.pre("skill", "skill", 1), self.pre("WebFetch", "web", 2), self.pre("rename_chat", "other", 3), self.pre("brand_new_tool", "other", 4)]
        entries = tasktrace.build(rows)["entries"]
        self.assertEqual([item["ok"] for item in entries], [True, True, True, True])
        self.assertTrue(all(item["seconds"] is None and item["end_unlogged"] for item in entries))

    def test_a_call_the_hook_is_started_for_with_no_end_row_is_still_open(self) -> None:
        entries = tasktrace.build([self.pre("Bash", "terminal", 1), self.pre("Read", "read", 2)])["entries"]
        self.assertEqual([item["ok"] for item in entries], [None, None])  # settled by Copilot's record or the turn's end (tasktrace.settle), as before

    def test_a_failure_of_a_tool_outside_the_matcher_is_still_a_failure(self) -> None:
        rows = [self.pre("WebFetch", "web", 1), self.post("WebFetch", "web", 4, "PostToolUseFailure", error="timeout")]
        item = tasktrace.build(rows)["entries"][0]
        self.assertEqual((item["ok"], item["seconds"], item["error"]), (False, 3.0, "timeout"))

    def test_an_old_log_that_has_the_end_row_of_such_a_tool_keeps_its_time(self) -> None:
        item = tasktrace.build([self.pre("skill", "skill", 1), self.post("skill", "skill", 3)])["entries"][0]
        self.assertEqual((item["ok"], item["seconds"]), (True, 2.0))

    def test_the_time_of_a_prompt_from_the_hook_log_counts_a_call_with_no_end_row_as_none(self) -> None:
        start = copilot_events.seconds("2026-11-25T10:00:00.000Z")
        rows = [self.pre("skill", "skill", 1, skill="x"), self.pre("Bash", "terminal", 2), self.post("Bash", "terminal", 7)]
        found = taskinsight.from_hook_log(rows, [{"at": start, "mine": True}])
        tools = {item["name"]: item for item in found[0]["tools"]}
        self.assertEqual((tools["Bash"]["seconds"], tools["Bash"]["ok"]), (5.0, True))
        self.assertEqual((tools["skill"]["seconds"], tools["skill"]["ok"]), (0.0, True))
        self.assertEqual(found[0]["skills"], ["x"])


if __name__ == "__main__":
    unittest.main()
