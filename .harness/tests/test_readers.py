"""1.9.10: the reader (`mapper`) is called by the agent itself when the task's Parallel subagents switch is on; readers and workers share the switch's number. A typed
`/generic-mapreduce` opens nothing any more (the skill is gone)."""

from __future__ import annotations

import json
import unittest
from typing import Any, Dict

import support  # noqa: F401  (puts the engine on sys.path)
import test_autorun_hooks as hooks
from support import REPO, payload, post_tool, pre_tool, subagent_start, subagent_stop
from taskcase import NAME, SESSION, TASK
from test_autorun_hooks import WORKER

from core import tasks
from modules.task import readers, subagents, taskagents

READER = {"agent_type": "mapper", "prompt": "Read docs/ part 1 and say where the late flag is set"}
TYPED = (
    'The user explicitly invoked the "/generic-mapreduce" skill. Follow its instructions now.\n\n'
    '<skill-context name="generic-mapreduce">\nBase directory for this skill: /x/.github/skills/generic-mapreduce\n</skill-context>\n\nlook at three places'
)


class ReaderCase(hooks.HookCase):
    def read(self, part: int = 1, **given: Any) -> Dict[str, Any]:
        return self.hook(pre_tool(SESSION, "Agent", dict(READER, prompt=f"Read part {part}", **given)))

    def workers(self, n: int) -> None:
        subagents.set_by_person(self.root, NAME, interactive=True, workers=n)

    def open_readers(self) -> int:
        return readers.open_count(tasks.read(self.root, TASK))


class SwitchTests(ReaderCase):
    def test_off_the_reader_is_refused_and_told_to_suggest_the_switch(self) -> None:
        self.prepare()
        out = self.read()
        self.assertEqual(self.decision(out), "deny")
        self.assertEqual(self.reason(out), readers.say("readers.deny.off"))
        self.assertIn("task subagents set --workers 2", self.reason(out))
        self.assertEqual(self.open_readers(), 0)

    def test_a_typed_slash_command_opens_nothing_any_more(self) -> None:
        self.prepare()
        self.prompt(TYPED)
        self.assertEqual(self.decision(self.read()), "deny")

    def test_without_a_task_the_reader_is_refused(self) -> None:
        out = self.read()
        self.assertEqual(self.decision(out), "deny")
        self.assertEqual(self.reason(out), readers.say("readers.deny.no_task", agent="mapper"))

    def test_on_the_agent_calls_readers_by_itself_up_to_the_number(self) -> None:
        self.prepare()
        self.workers(2)
        self.assertEqual(self.read(1), {})
        self.assertEqual(self.read(2), {})
        out = self.read(3)
        self.assertEqual(self.decision(out), "deny")
        self.assertEqual(self.reason(out), readers.say("readers.deny.busy", open=2, max=2))
        self.assertEqual(self.open_readers(), 2)

    def test_readers_and_workers_share_the_number(self) -> None:
        self.prepare()
        self.workers(2)
        self.assertEqual(self.call(), {}, "a worker")
        self.assertEqual(self.read(1), {}, "and a reader")
        self.assertEqual(self.decision(self.read(2)), "deny", "a second reader: two run already")
        out = self.call(prompt="another job")
        self.assertEqual(self.decision(out), "deny", "a second worker too")
        self.assertIn("2", self.reason(out))

    def test_a_reader_is_told_it_only_reads(self) -> None:
        self.prepare()
        self.workers(2)
        text = self.context(self.hook(subagent_start(SESSION, "mapper")))
        self.assertIn("只读", text)


class EndTests(ReaderCase):
    def test_the_subagent_stop_ends_one_and_lets_the_next_in(self) -> None:
        self.prepare()
        self.workers(2)
        self.read(1)
        self.read(2)
        self.hook(subagent_stop(SESSION, "mapper", message="found it"))  # no id (VS Code) and two open: nobody can tell which, nothing ends
        self.assertEqual(self.open_readers(), 2)
        self.hook(post_tool(SESSION, "Agent", dict(READER, prompt="Read part 1"), "the late flag is set in loader.sql:12"))  # the return of a call that ran inside it (VS Code)
        self.assertEqual(self.open_readers(), 1)
        self.assertEqual(self.read(3), {})

    def test_a_background_call_is_named_by_its_result_and_ended_by_its_id(self) -> None:
        self.prepare()
        self.workers(2)
        self.read(1)
        self.hook(post_tool(SESSION, "Agent", dict(READER, prompt="Read part 1"), "Agent started in background with agent_id: reader-0001"))
        self.assertEqual(self.open_readers(), 1, "started in the background: it runs on")
        self.hook(subagent_stop(SESSION, "mapper", "reader-0001", "done"))
        self.assertEqual(self.open_readers(), 0)

    def test_a_failed_call_ends(self) -> None:
        self.prepare()
        self.workers(2)
        self.read(1)
        self.hook(payload("PostToolUseFailure", SESSION, tool_name="Agent", tool_input=dict(READER, prompt="Read part 1"), error="no such agent"))
        self.assertEqual(self.open_readers(), 0)

    def test_the_board_shows_how_many_read_now(self) -> None:
        self.prepare()
        self.workers(3)
        self.read(1)
        found = taskagents.of(self.root, TASK, tasks.read(self.root, TASK))
        self.assertEqual(found["mapper"], {"started": 1, "limit": 3})


class FileTests(unittest.TestCase):
    def test_the_typed_command_and_its_grant_are_gone(self) -> None:
        self.assertFalse((REPO / ".harness" / "engine" / "modules" / "task" / "mapreduce.py").exists())
        policy = json.loads((REPO / ".harness" / "policies" / "task.json").read_text(encoding="utf-8"))
        self.assertNotIn("mapreduce", policy)
        agent = (REPO / ".github" / "agents" / "mapper.agent.md").read_text(encoding="utf-8")
        self.assertIn("tools: ['read', 'search']", agent)  # a reader cannot write: by its tool list


if __name__ == "__main__":
    unittest.main()
