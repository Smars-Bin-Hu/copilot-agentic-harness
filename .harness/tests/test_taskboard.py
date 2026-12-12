"""The board and the task analysis (B28, M12-1, M6-6): the waiting mark, `task list --text|--watch`, `task board`,
Copilot's session record, where a task's time and usage went, the two pages."""

from __future__ import annotations

import io
import json
import re
import os
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

from support import HarnessTestCase, payload
from taskcase import NAME, SESSION, TASK, TaskCase

from core import copilot_events, messages, tasks
from core.paths import logs_dir
from modules.task import task as task_ops
from modules.task import common, taskboard, taskhtml, taskinsight, tasklife
from modules.task.common import CommandError

S1, S2 = "session-one", "session-two"
BASE = tasks.TASKS_DIR
SECRET = "PROMPT-TEXT-THAT-MUST-NOT-LEAK"


def stamp(start: datetime, seconds: float) -> str:
    return (start + timedelta(seconds=seconds)).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def row(kind: str, start: datetime, seconds: float, agent: str = "", **data: Any) -> Dict[str, Any]:
    found = {"type": kind, "timestamp": stamp(start, seconds), "data": data}
    if agent:
        found["agentId"] = agent
    return found


def one_prompt(start: datetime, usage: float, premium: int, context: int) -> List[Dict[str, Any]]:
    """A prompt of 60 seconds: 10 s model, a 20 s tool that waited 5 s for the person, 8 s model, a 12 s subagent, 10 s model."""
    return [
        row("user.message", start, 0, content=SECRET, delivery="idle"),
        row("assistant.turn_start", start, 0),
        row("assistant.message", start, 10, model="m1"),
        row("tool.execution_start", start, 10, toolCallId="t1", toolName="bash", arguments={"command": SECRET}),
        row("permission.requested", start, 11, requestId="p1"),
        row("permission.completed", start, 16, requestId="p1", toolCallId="t1", decisionSource="user"),
        row("permission.requested", start, 17, requestId="p2"),
        row("permission.completed", start, 17.01, requestId="p2", toolCallId="t1", decisionSource="host_policy"),
        row("tool.execution_complete", start, 30, toolCallId="t1", success=True, toolTelemetry={"metrics": {"result_token_count": 7000}}),
        row("assistant.turn_end", start, 30),
        row("assistant.turn_start", start, 30),
        row("assistant.message", start, 38, model="m1"),
        row("tool.execution_start", start, 38, toolCallId="t2", toolName="task"),
        row("user.message", start, 38.5, agent="a1", content="to the subagent"),
        row("assistant.turn_start", start, 38.5, agent="a1"),
        row("tool.execution_start", start, 39, agent="a1", toolCallId="s1", toolName="view"),
        row("tool.execution_complete", start, 40, agent="a1", toolCallId="s1", success=True),
        row("subagent.completed", start, 50, agent="a1", agentName="reviewer", model="m2", totalTokens=3000, durationMs=12000, totalToolCalls=1),
        row("tool.execution_complete", start, 50, toolCallId="t2", success=False),
        row("assistant.turn_end", start, 50),
        row("assistant.turn_start", start, 50),
        row("assistant.message", start, 60, model="m1"),
        row("assistant.turn_end", start, 60),
        row("session.usage_checkpoint", start, 60.1, totalNanoAiu=int(usage * 1e9), totalPremiumRequests=premium,
            promptCacheBreakState=[{"models": {"m1": {"prompt_tokens": context}}}]),
    ]


def compacted(start: datetime, seconds: float, agent: str = "") -> List[Dict[str, Any]]:
    """A compaction as Copilot wrote it (numbers from a real session, 2026-10-12): the context was nearly full."""
    return [
        row("session.compaction_start", start, seconds, agent, systemTokens=13580, conversationTokens=40081, toolDefinitionsTokens=7502,
            currentTokens=80222, tokenLimit=100000, trigger="threshold"),
        row("session.compaction_complete", start, seconds + 20, agent, success=True, preCompactionTokens=80222, postCompactionTokens=28273,
            preCompactionMessagesLength=98, messagesRemoved=88, tokensRemoved=32893, summaryContent="<overview>" + SECRET + "</overview>"),
    ]


def called(start: datetime, seconds: float, sent: int, read: int, wrote: int, lives: int = 300, agent: str = "", model: str = "m1", **more: Any) -> Dict[str, Any]:
    """One model call as Copilot wrote it (field names from a real session, 2026-10-28): the cache lives until `cacheExpiresAt`."""
    use = {"model": model, "inputTokens": sent, "cacheReadTokens": read, "cacheWriteTokens": wrote, "outputTokens": 50,
           "cacheExpiresAt": stamp(start, seconds + lives), **more}
    return row("session.usage_record", start, seconds, agent, usage={key: value for key, value in use.items() if value is not None})


def page_data(text: str) -> Dict[str, Any]:
    """The JSON a page carries for its scripts."""
    start = text.index('<script type="application/json" id="data">') + len('<script type="application/json" id="data">')
    return json.loads(text[start:text.index("</script>", start)])


class EventsFileTests(unittest.TestCase):
    def setUp(self) -> None:
        import tempfile

        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self.path = Path(self._temporary.name) / "events.jsonl"
        self.start = datetime(2026, 1, 1, 10, 0, 0, tzinfo=timezone.utc)

    def write(self, rows: List[Dict[str, Any]], extra: str = "") -> None:
        self.path.write_text("\n".join(json.dumps(item) for item in rows) + "\n" + extra, encoding="utf-8")

    def test_times_are_read_with_a_z_and_with_an_offset(self) -> None:
        self.assertEqual(copilot_events.seconds("2026-01-01T00:00:01.500Z"), copilot_events.seconds("2026-01-01T00:00:01.500000+00:00"))
        self.assertEqual(copilot_events.seconds("2026-01-01T00:00:01.5Z") - copilot_events.seconds("2026-01-01T00:00:00Z"), 1.5)
        for bad in (None, "", "yesterday", 12):
            self.assertIsNone(copilot_events.seconds(bad))

    def test_a_prompt_is_split_into_model_tool_approval_and_subagent_time(self) -> None:
        self.write([row("session.start", self.start, -1, selectedModel="m1")] + one_prompt(self.start, 12.5, 1, 40000))
        record = copilot_events.read(self.path)
        self.assertEqual(len(record["prompts"]), 1)
        prompt = record["prompts"][0]
        self.assertEqual((prompt["turns"], round(prompt["model_s"]), round(prompt["turn_s"]), round(prompt["approval_s"]), round(prompt["subagent_s"])), (3, 28, 60, 5, 12))
        self.assertEqual(round(prompt["end"] - prompt["at"]), 60)
        self.assertEqual([(tool["name"], round(tool["seconds"]), tool["ok"], tool["result_tokens"]) for tool in prompt["tools"]], [("bash", 15, True, 7000.0), ("task", 12, False, None)])
        self.assertEqual((prompt["aiu"], prompt["premium_requests"], prompt["context_tokens"]), (12.5, 1.0, 40000))
        self.assertEqual([(run["agent"], run["tokens"], run["seconds"]) for run in prompt["subagents"]], [("reviewer", 3000.0, 12.0)])

    def test_usage_is_the_difference_between_two_checkpoints(self) -> None:
        self.write(one_prompt(self.start, 10, 1, 40000) + one_prompt(self.start + timedelta(seconds=200), 25, 3, 60000))
        first, second = copilot_events.read(self.path)["prompts"]
        self.assertEqual((first["aiu"], second["aiu"], second["premium_requests"], second["context_tokens"]), (10.0, 15.0, 2.0, 60000))

    def test_nothing_of_what_was_said_is_kept(self) -> None:
        self.write(one_prompt(self.start, 1, 1, 1))
        self.assertNotIn(SECRET, json.dumps(copilot_events.read(self.path)))

    def test_the_command_of_a_terminal_call_is_kept_only_when_asked(self) -> None:
        """1.8.22: the Agent actions tab asks for it; a report, the board's numbers and the review never do."""
        self.write(one_prompt(self.start, 1, 1, 1))
        self.assertEqual(copilot_events.read(self.path)["prompts"][0]["commands"], [])
        self.assertEqual([item["command"] for item in copilot_events.read(self.path, 0, True)["prompts"][0]["commands"]], [SECRET])

    def test_a_file_that_is_missing_broken_or_empty_gives_none(self) -> None:
        self.assertIsNone(copilot_events.read(self.path))
        self.write([], "not json\n{\"type\": 1}\n[]\n")
        self.assertIsNone(copilot_events.read(self.path))
        self.write(one_prompt(self.start, 1, 1, 1), "{half a line")
        self.assertEqual(len(copilot_events.read(self.path)["prompts"]), 1)

    def test_a_compaction_goes_with_its_prompt_as_numbers_only(self) -> None:
        first = one_prompt(self.start, 1, 1, 80000)
        self.write(first[:-1] + compacted(self.start, 61) + first[-1:] + one_prompt(self.start + timedelta(seconds=200), 2, 1, 30000))
        before, after = copilot_events.read(self.path)["prompts"]
        self.assertEqual([{key: value for key, value in item.items() if key != "at"} for item in before["compactions"]],
                         [{"trigger": "threshold", "ok": True, "before": 80222, "after": 28273, "limit": 100000, "messages_removed": 88, "aiu": None}])  # the record gave no cost of the summing up: none is made up
        self.assertEqual(after["compactions"], [])
        done = {"success": True, "compactionTokensUsed": {"copilotUsage": {"totalNanoAiu": 181701500}}}
        self.assertEqual(copilot_events.compaction({}, done, 1.0)["aiu"], 0.1817015)  # as Copilot counted it (a real record, 2026-12-01)
        self.assertIsNone(copilot_events.compaction({}, {"compactionTokensUsed": "x"}, 1.0)["aiu"])
        self.assertNotIn(SECRET, json.dumps(copilot_events.read(self.path)))  # the summary is never taken

    def test_an_older_compaction_has_no_trigger_and_a_subagents_is_not_the_sessions(self) -> None:
        older = [row("session.compaction_start", self.start, 61, systemTokens=11080, currentTokens="many"),
                 row("session.compaction_complete", self.start, 62, success=True, preCompactionTokens=2651, postCompactionTokens=678, messagesRemoved=13)]
        self.write(one_prompt(self.start, 1, 1, 1) + older + compacted(self.start, 70, agent="a1"))
        (found,) = copilot_events.read(self.path)["prompts"][1]["compactions"]  # after the turn, with no trigger: a /compact of the person, a prompt of its own (1.6.113)
        self.assertEqual((found["trigger"], found["before"], found["after"], found["limit"]), ("", 2651, 678, None))

    def test_a_compact_the_person_asked_for_is_a_prompt_of_its_own_with_its_time_and_credits(self) -> None:
        """Copilot writes no message for /compact: it went into the prompt before it, with no time, and its credits into whichever prompt came next (1.6.113)."""
        manual = [row("session.compaction_start", self.start, 70, currentTokens=52000, tokenLimit=100000),
                  row("session.compaction_complete", self.start, 82, success=True, preCompactionTokens=52000, postCompactionTokens=9000, messagesRemoved=14),
                  row("session.usage_checkpoint", self.start, 83, totalNanoAiu=int(1.5e9), totalPremiumRequests=2)]
        self.write(one_prompt(self.start, 1, 1, 1) + manual + one_prompt(self.start + timedelta(seconds=200), 3, 3, 1))
        first, compact, last = copilot_events.read(self.path)["prompts"]
        self.assertEqual((first["compactions"], first["aiu"]), ([], 1.0))
        self.assertEqual((compact["text"], compact["compact"], round(compact["end"] - compact["at"]), compact["model_s"], compact["aiu"], compact["premium_requests"]),
                         ("/compact", True, 12, 12.0, 0.5, 1.0))
        self.assertEqual([item["messages_removed"] for item in compact["compactions"]], [14])
        self.assertEqual((last["aiu"], last.get("compact")), (1.5, None))

    def test_a_compaction_just_after_a_message_or_inside_a_turn_is_copilots_own(self) -> None:
        early = [row("user.message", self.start, 0, content="go"),
                 row("session.compaction_start", self.start, 1, currentTokens=95000), row("session.compaction_complete", self.start, 5, success=True, messagesRemoved=40),
                 row("assistant.turn_start", self.start, 6), row("assistant.message", self.start, 8, model="m1")]
        self.write(early + compacted(self.start, 9))
        (prompt,) = copilot_events.read(self.path)["prompts"]
        self.assertEqual([item["messages_removed"] for item in prompt["compactions"]], [40, 88])

    def test_a_model_call_gives_its_cache_numbers_and_whether_the_cache_before_had_run_out(self) -> None:
        self.write(one_prompt(self.start, 1, 1, 1) + [
            called(self.start, 10, 1000, 0, 990),                         # the first call of the model
            called(self.start, 70, 1100, 990, 110),                       # a minute later: the cache lives
            called(self.start, 700, 1300, 100, 1200),                     # ten minutes later: it had run out
            called(self.start, 710, 1300, None, 5),                       # no read number: not a call to count as 0%
            called(self.start, 720, 9999, 0, 9999, agent="a1"),           # a subagent's own call
            called(self.start, 730, 500, 0, 500, model="m2")])            # another model has a cache of its own
        calls = copilot_events.read(self.path)["prompts"][0]["cache_calls"]
        self.assertEqual([(call["state"], call["input"], call["read"], call["write"], call["gap_s"]) for call in calls],
                         [("first", 1000, 0, 990, None), ("warm", 1100, 990, 110, 60.0), ("expired", 1300, 100, 1200, 630.0), ("first", 500, 0, 500, None)])
        self.assertEqual(round(calls[0]["expires"] - calls[0]["at"]), 300)

    def test_an_unchanged_file_is_not_read_again_and_each_caller_gets_its_own_copy(self) -> None:
        """1.6.109: the board reads the record of every open task every few seconds, and a long session's file has megabytes."""
        self.write(one_prompt(self.start, 1, 1, 1))
        with mock.patch.object(copilot_events, "_read", wraps=copilot_events._read) as parsed:
            first = copilot_events.read(self.path)
            first["prompts"][0]["mine"] = True  # the report marks the prompts it reads
            second = copilot_events.read(self.path)
            self.assertEqual(parsed.call_count, 1)
            self.assertNotIn("mine", second["prompts"][0])
            self.write(one_prompt(self.start, 1, 1, 1) + one_prompt(self.start + timedelta(seconds=200), 2, 1, 1))  # Copilot wrote on
            self.assertEqual(len(copilot_events.read(self.path)["prompts"]), 2)
            self.assertEqual(parsed.call_count, 2)

    def test_the_file_is_looked_for_under_copilot_home(self) -> None:
        folder = self.path.parent / "session-state" / "abc"
        folder.mkdir(parents=True)
        (folder / "events.jsonl").write_text("{}\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"COPILOT_HOME": str(self.path.parent)}):
            self.assertEqual(copilot_events.events_path("abc"), folder / "events.jsonl")
            self.assertIsNone(copilot_events.events_path("missing"))
            self.assertIsNone(copilot_events.events_path("../abc"))


class ChildLogTests(unittest.TestCase):
    """1.6.109: which logs are a session's children was read from every whole log, for every open task, every few seconds; logs pile up until `harness logs prune`."""

    def setUp(self) -> None:
        import tempfile

        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.folder = logs_dir(self.root) / "vscode"
        self.folder.mkdir(parents=True)

    def log(self, name: str, *rows: Dict[str, Any], head: str = "", tail: str = "") -> None:
        (self.folder / f"{name}.jsonl").write_text(head + "".join(json.dumps(item) + "\n" for item in rows) + tail, encoding="utf-8")

    def children(self, since: str = "") -> List[str]:
        return sorted(item["session_id"] for item in common.child_sessions(self.root, "vscode", "boss", since))

    def test_only_a_child_is_read_whole(self) -> None:
        for number in range(5):
            self.log(f"other{number}", {"at": "2026-11-03T08:00:00Z", "parent_session_id": "someone"}, {"at": "2026-11-03T09:00:00Z"})
        self.log("kid", {"at": "2026-11-03T08:00:00Z", "parent_session_id": "boss"}, {"at": "2026-11-03T09:00:00Z", "blob": "x" * 100000})  # a last line longer than the end that is read
        self.log("half", {"at": "2026-11-03T08:00:00Z", "parent_session_id": "boss"}, {"at": "2026-11-03T09:00:00Z"}, head="{not json\n", tail='{"at": "2026-11-03T1')
        self.log("over", {"at": "2026-10-01T08:00:00Z", "parent_session_id": "boss"}, {"at": "2026-10-01T09:00:00Z"})  # ended before the task began
        self.log("boss", {"at": "2026-11-03T08:00:00Z", "parent_session_id": "boss"})
        (self.folder / "empty.jsonl").write_text("", encoding="utf-8")
        with mock.patch.object(common, "read_lines", wraps=common.read_lines) as whole:
            self.assertEqual(self.children("2026-11-01T00:00:00Z"), ["half", "kid"])
            self.assertEqual(whole.call_count, 2)
        self.assertEqual(self.children(), ["half", "kid", "over"])

    def test_one_board_pass_lists_the_folder_once_for_every_task(self) -> None:
        """1.8.x: the folder was listed once per task per pass; outside a pass every call is current."""
        from core import filecache

        self.log("kid", {"at": "2026-11-03T08:00:00Z", "parent_session_id": "boss"}, {"at": "2026-11-03T09:00:00Z"})
        real = os.scandir
        with mock.patch.object(os, "scandir", wraps=real) as listed:
            with filecache.one_pass():
                for task in range(10):
                    self.assertEqual(self.children(), ["kid"])
            self.assertEqual(listed.call_count, 1)
            with filecache.one_pass():
                self.log("kid2", {"at": "2026-11-03T08:00:00Z", "parent_session_id": "boss"}, {"at": "2026-11-03T09:00:00Z"})
                self.assertEqual(self.children(), ["kid", "kid2"])  # a new pass sees the new log
            self.assertEqual(listed.call_count, 2)
            self.children()
            self.children()  # no pass (gate review, report): current every time
            self.assertEqual(listed.call_count, 4)

    def test_a_log_that_changed_is_looked_at_again(self) -> None:
        self.log("late", {"at": "2026-11-03T08:00:00Z"})
        self.assertEqual(self.children(), [])
        self.log("late", {"at": "2026-11-03T08:00:00Z", "parent_session_id": "boss"}, {"at": "2026-11-03T10:00:00Z"})
        self.assertEqual(self.children("2026-11-03T09:00:00Z"), ["late"])
        self.assertEqual(common.child_sessions(self.root, "../vscode", "boss", ""), [])


class ReposOfTests(HarnessTestCase):
    """1.8.x: DEV/ of an open task was walked (iterdir, then rglob of each repository) for every call of the queue; once per board pass is enough."""

    def setUp(self) -> None:
        super().setUp()
        from modules.task import taskqueue

        self.queue = taskqueue
        self.dev = tasks.dev_dir(self.root, "job")
        (self.dev / "repo-a" / "deep" / "er").mkdir(parents=True)
        (self.dev / "repo-a" / "deep" / "er" / "x.sql").write_text("select 1", encoding="utf-8")
        (self.dev / "repo-b" / "empty").mkdir(parents=True)
        (self.dev / "other").mkdir()
        (self.dev / "other" / "y.sql").write_text("select 2", encoding="utf-8")

    def test_a_pass_looks_at_the_folder_once_and_a_new_pass_looks_again(self) -> None:
        from core import filecache

        data = {"task": "job", "deletes": ["repo-c/old.sql"]}
        known = ["repo-a", "repo-b", "repo-c"]
        self.assertEqual(self.queue.repos_of(self.root, data, known), ["repo-a", "repo-c"])  # an empty tree and a folder nobody knows are none
        with mock.patch.object(os, "walk", wraps=os.walk) as walked, mock.patch.object(Path, "iterdir", autospec=True, side_effect=Path.iterdir) as listed:
            with filecache.one_pass():
                for _ in range(6):
                    self.assertEqual(self.queue.repos_of(self.root, data, known), ["repo-a", "repo-c"])
            once = (walked.call_count, listed.call_count)
            with filecache.one_pass():
                (self.dev / "repo-b" / "z.sql").write_text("select 3", encoding="utf-8")
                self.assertEqual(self.queue.repos_of(self.root, data, known), ["repo-a", "repo-b", "repo-c"])
            self.assertEqual(listed.call_count, 2 * once[1])
            self.assertEqual(once[1], 1)
            self.queue.repos_of(self.root, data, known)
            self.queue.repos_of(self.root, data, known)  # no pass (a command): every call looks
            self.assertEqual(listed.call_count, 4)


class BoardCase(HarnessTestCase):
    def setUp(self) -> None:
        super().setUp()
        for session in (S1, S2):
            self.prompt(session)
        patcher = mock.patch.dict(os.environ, {"COPILOT_HOME": self.env["COPILOT_HOME"]})
        patcher.start()
        self.addCleanup(patcher.stop)

    def prompt(self, session: str = S1, text: str = "hello") -> Dict[str, Any]:
        return self.hook(payload("UserPromptSubmit", session, prompt=text))

    def stop(self, session: str = S1, **fields: Any) -> Dict[str, Any]:
        return self.hook(payload("Stop", session, **fields))

    def new(self, name: str = "job", kind: str = "rca", session: str = S1) -> Dict[str, Any]:
        return self.cli_json("task", "new", name, "--kind", kind, "--session-id", session)

    def data(self, name: str = "job") -> Dict[str, Any]:
        return json.loads((self.root / BASE / name / ".task" / "task.json").read_text(encoding="utf-8"))

    def listed(self, *extra: str) -> Dict[str, Any]:
        return self.cli_json("task", "list", *extra)

    def prompt_times(self, session: str = S1) -> List[datetime]:
        return [datetime.fromisoformat(item["at"]) for item in self.session_log(session) if item["event"] == "UserPromptSubmit"]

    def copilot_record(self, session: str, rows: List[Dict[str, Any]]) -> None:
        folder = Path(self.env["COPILOT_HOME"]) / "session-state" / session
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "events.jsonl").write_text("\n".join(json.dumps(item) for item in rows) + "\n", encoding="utf-8")


class WaitingMarkTests(BoardCase):
    def test_a_stop_marks_the_task_and_the_next_prompt_takes_the_mark_away(self) -> None:
        self.new()
        self.assertIsNone(self.data()["waiting"])
        before = self.data()["updated_at"]
        self.stop()
        mark = self.data()["waiting"]
        self.assertEqual(mark["why"], "stopped")
        self.assertEqual(self.data()["updated_at"], before)
        found = self.listed()
        self.assertEqual((found["waiting"], found["tasks"][0]["waiting"], found["tasks"][0]["waiting_why"]), (1, "等你", "stopped"))
        self.assertEqual(found["tasks"][0]["waiting_since"], mark["since"])
        self.assertIsInstance(found["tasks"][0]["waited_s"], int)
        self.prompt()
        self.assertIsNone(self.data()["waiting"])
        self.assertEqual(self.listed()["waiting"], 0)

    def test_a_blocked_stop_leaves_no_mark_and_the_stop_after_it_does(self) -> None:
        self.new()
        self.prompt()
        self.hook({
            **payload("PostToolUse", S1, tool_name="Write", tool_input={"path": f"{self.root.resolve()}/{BASE}/job/RCA.md", "file_text": "x"},
                      tool_result={"result_type": "success", "text_result_for_llm": "ok"}),
            "cwd": str(self.root.resolve()),
        })
        blocked = self.stop()
        self.assertEqual(blocked.get("decision"), "block", blocked)
        self.assertIsNone(self.data()["waiting"])
        self.stop(stop_hook_active=True)
        self.assertEqual(self.data()["waiting"]["why"], "stopped")

    def test_a_session_without_a_task_and_a_subagent_mark_nothing(self) -> None:
        self.stop()
        self.new(session=S2)
        self.stop(S1)
        self.assertIsNone(self.data()["waiting"])

    def test_an_approval_that_waits_wins_over_the_mark_and_the_longest_wait_is_on_top(self) -> None:
        self.new("stopped")
        self.new("plan", "dev", session=S2)
        self.stop(S1)
        (self.root / BASE / "plan" / "PLAN.md").write_text("# plan\n", encoding="utf-8")
        old = (datetime.now(timezone.utc) - timedelta(hours=3)).timestamp()
        os.utime(self.root / BASE / "plan" / "PLAN.md", (old, old))
        self.stop(S2)
        rows = self.listed()["tasks"]
        self.assertEqual([(item["name"], item["waiting_why"]) for item in rows], [("plan", "plan"), ("stopped", "stopped")])
        self.assertGreater(rows[0]["waited_s"], 3 * 3600 - 5)

    def test_picking_the_task_up_again_takes_the_mark_away_and_is_remembered(self) -> None:
        self.new()
        self.stop()
        self.cli_json("task", "open", "job", "--session-id", S2)
        data = self.data()
        self.assertIsNone(data["waiting"])
        self.assertEqual([item["session_id"] for item in data["sessions"]], [S1, S2])

    def test_a_cancelled_prompt_waits_for_the_person_until_a_new_turn(self) -> None:
        self.new()
        self.prompt()  # takes away any mark: a cancel fires no Stop hook
        record = [
            {"type": "user.message", "data": {}, "timestamp": "2026-10-19T10:00:00.000Z"},
            {"type": "assistant.turn_start", "data": {}, "timestamp": "2026-10-19T10:00:01.000Z"},
            {"type": "abort", "data": {"reason": "user_initiated"}, "agentId": "sub", "timestamp": "2026-10-19T10:00:02.000Z"},
        ]
        self.copilot_record(S1, record)
        self.assertEqual(self.listed()["waiting"], 0)  # a subagent's abort is not the person's
        record += [
            {"type": "abort", "data": {"reason": "user_initiated"}, "timestamp": "2026-10-19T10:00:03.000Z"},
            {"type": "assistant.turn_end", "data": {}, "timestamp": "2026-10-19T10:00:03.100Z"},
            {"type": "session.shutdown", "data": {}, "timestamp": "2026-10-19T10:00:04.000Z"},
        ]
        self.copilot_record(S1, record)
        found = self.listed()
        row = found["tasks"][0]
        self.assertEqual((found["waiting"], row["waiting_why"], row["waiting"]), (1, "cancelled", "已取消，等你"))
        self.assertEqual(datetime.fromisoformat(row["waiting_since"]), datetime(2026, 10, 19, 10, 0, 3, tzinfo=timezone.utc))
        now = tasklife.waiting_now(self.root, f"{BASE}/job", self.data())
        report = taskinsight.add_open_wait({"totals": {"waiting_s": 0.0}, "waits": [], "prompts": [], "findings": []}, now)
        self.assertEqual(report["waits"][0]["reason"], "cancelled")
        for kind in ("assistant.turn_start", "user.message"):
            self.copilot_record(S1, record + [{"type": kind, "data": {}, "timestamp": "2026-10-19T10:01:00.000Z"}])
            self.assertEqual(self.listed()["waiting"], 0, kind)

    def test_the_log_names_the_task_of_a_prompt(self) -> None:
        self.new()
        self.prompt()
        rows = [item for item in self.session_log(S1) if item["event"] == "UserPromptSubmit"]
        self.assertNotIn("task", rows[0])
        self.assertEqual((rows[-1]["kind"], rows[-1]["task"]), ("task", f"{BASE}/job"))


class PauseTests(BoardCase):
    def test_a_task_put_aside_does_not_wait_and_comes_back_on_resume(self) -> None:
        self.new()
        self.stop()
        tasklife.pause(self.root, "job", interactive=True)
        found = self.listed()
        self.assertEqual((found["waiting"], found["paused"], found["tasks"][0]["waiting"]), (0, 1, ""))
        self.assertTrue(found["tasks"][0]["paused_since"])
        self.assertIn("搁置", taskboard.table(found))
        marked = self.data()["waiting"]["since"]
        tasklife.resume(self.root, "job", interactive=True)
        data = self.data()
        self.assertIsNone(data["paused"])
        self.assertEqual(data["waiting"]["since"], marked)  # the mark stays: `waited_since` leaves the time aside out
        self.assertEqual(self.listed()["waiting"], 1)
        self.assertEqual([item["what"] for item in data["events"]][-2:], ["pause", "unpause"])

    def after_a_night(self, aside: Any, back: Any) -> Dict[str, Any]:
        """The row of a task that waited 2 h, was put aside for 14 h and came back 30 min ago."""
        now = datetime.now(timezone.utc)
        at = lambda hours: (now - timedelta(hours=hours)).isoformat()  # noqa: E731
        path = self.root / BASE / "job" / ".task" / "task.json"
        self.new()
        self.stop()
        data = self.data()
        data["waiting"]["since"] = at(16.5)
        path.write_text(json.dumps(data), encoding="utf-8")
        aside()
        back()
        data = self.data()
        data["events"][-2]["at"], data["events"][-1]["at"] = at(14.5), at(0.5)
        path.write_text(json.dumps(data), encoding="utf-8")
        return self.listed()["tasks"][0]

    def test_a_wait_goes_on_from_where_it_stood_after_a_pause(self) -> None:
        row = self.after_a_night(lambda: tasklife.pause(self.root, "job", interactive=True), lambda: tasklife.resume(self.root, "job", interactive=True))
        self.assertAlmostEqual(row["waited_s"] / 3600, 2.5, places=2)  # not 30 min, and not the night

    def test_a_wait_goes_on_from_where_it_stood_after_off_work(self) -> None:
        row = self.after_a_night(lambda: tasklife.offwork(self.root, interactive=True), lambda: tasklife.onwork(self.root, interactive=True))
        self.assertAlmostEqual(row["waited_s"] / 3600, 2.5, places=2)

    def test_the_clock_of_a_wait_stands_still_and_reads_what_the_board_says(self) -> None:
        """The task page counts up from it: the stage card and the card of waits must say one number, and a clock that moved at every poll would draw the page again."""
        row = self.after_a_night(lambda: tasklife.pause(self.root, "job", interactive=True), lambda: tasklife.resume(self.root, "job", interactive=True))
        read = (datetime.now(timezone.utc) - datetime.fromisoformat(row["waiting_from"])).total_seconds()
        self.assertAlmostEqual(read, row["waited_s"], delta=3)
        data = self.data()
        self.assertEqual(tasklife.wait_clock(data, row["waiting_since"]), tasklife.wait_clock(data, row["waiting_since"]))
        self.assertEqual(tasklife.wait_clock(data, "not a time"), "")
        self.assertEqual(self.listed()["tasks"][0]["waiting_from"], row["waiting_from"])

    def test_the_night_is_not_counted_for_what_the_chat_waits_for(self) -> None:
        """Copilot asked, the person left with Off work and came back: the question is still there, seen before the night."""
        row = self.after_a_night(lambda: tasklife.offwork(self.root, interactive=True), lambda: tasklife.onwork(self.root, interactive=True))
        asked = (datetime.now(timezone.utc) - timedelta(hours=16.5)).isoformat()
        self.assertTrue(taskboard.with_ask(row, {"kind": "confirm", "command": "ls", "since": asked}, (), self.root))
        self.assertAlmostEqual(row["waited_s"] / 3600, 2.5, places=2)

    def test_a_prompt_in_the_tasks_session_takes_it_back(self) -> None:
        self.new()
        tasklife.pause(self.root, "job", interactive=True, force=True)  # the agent has not stopped in this test
        self.prompt()
        self.assertIsNone(self.data()["paused"])
        self.assertEqual(self.data()["events"][-1]["what"], "unpause")

    def test_pause_and_resume_are_the_persons(self) -> None:
        self.new()
        self.stop()  # the agent has stopped: a person may act
        for command in ("pause", "resume"):
            result = self.cli("task", command, "--task", "job")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("不由 agent 运行", result.stdout + result.stderr)
        self.assertFalse(self.data().get("paused"))
        with self.assertRaises(CommandError):
            tasklife.resume(self.root, "job", interactive=True)
        tasklife.pause(self.root, "job", interactive=True)
        with self.assertRaises(CommandError):
            tasklife.pause(self.root, "job", interactive=True)

    def test_offwork_pauses_every_idle_task_and_onwork_takes_back_only_those(self) -> None:
        """M38-2: one click at the end of the day; a task paused by hand before stays paused the next morning."""
        self.new("aaa")
        self.stop()
        self.new("bbb", session=S2)
        self.stop(S2)
        tasklife.pause(self.root, "bbb", interactive=True)  # by hand, before
        self.new("ccc")
        self.stop()
        found = tasklife.offwork(self.root, interactive=True)
        self.assertEqual(sorted(found["paused"]), ["aaa", "ccc"])
        self.assertEqual(self.data("aaa")["paused"]["by"], tasklife.OFFWORK)
        rows = {row["name"]: row for row in self.listed()["tasks"]}
        self.assertEqual((rows["aaa"]["paused_by"], rows["bbb"]["paused_by"]), ("offwork", ""))
        back = tasklife.onwork(self.root, interactive=True)
        self.assertEqual((sorted(back["resumed"]), back["still_paused"]), (["aaa", "ccc"], ["bbb"]))
        self.assertFalse(self.data("aaa").get("paused"))
        self.assertTrue(self.data("bbb")["paused"])

    def test_offwork_leaves_a_task_the_agent_is_working_on(self) -> None:
        self.new()  # in the middle of a turn: no Stop yet
        with mock.patch.object(tasklife, "at_work", return_value=True):
            found = tasklife.offwork(self.root, interactive=True)
        self.assertEqual((found["paused"], found["left"]), ([], ["job"]))
        self.assertFalse(self.data().get("paused"))

    def write_task(self, name: str, **fields: Any) -> None:
        path = self.root / BASE / name / ".task" / "task.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data.update(fields)
        path.write_text(json.dumps(data), encoding="utf-8")

    def test_offwork_pauses_what_waits_for_the_person_whatever_the_turn_state(self) -> None:
        """1.8.25: a plan that waits while the session made a hook call lately is a wait; only a task really working, and one under autorun, are left and named by reason."""
        self.new("plan", "dev")
        (self.root / BASE / "plan" / "PLAN.md").write_text("# plan\n", encoding="utf-8")
        self.new("busy", session=S2)  # waits for nothing: the agent is in the middle of a turn
        self.prompt("s3")
        self.new("auto", session="s3")
        self.write_task("auto", autorun={"state": "on"})
        for name in ("plan", "busy"):
            self.assertTrue(tasklife.at_work(self.root, self.data(name)), name)
        found = tasklife.offwork(self.root, interactive=True)
        self.assertEqual(found["paused"], ["plan"])
        self.assertEqual((found["left_work"], found["left_autorun"]), (["busy"], ["auto"]))
        self.assertEqual(self.data("plan")["paused"]["by"], tasklife.OFFWORK)
        self.assertFalse(self.data("busy").get("paused"))
        self.assertFalse(self.data("auto").get("paused"))
        back = tasklife.onwork(self.root, interactive=True)  # as it was: the plan goes on waiting, the night is not counted
        self.assertEqual(back["resumed"], ["plan"])
        self.assertFalse(self.data("plan").get("paused"))
        first = self.listed()["tasks"][0]
        self.assertEqual(first["waiting_why"] or first.get("after_turn"), "plan")  # 1.8.49: while the agent works, the plan waits for the turn to end

    def test_offwork_pauses_a_task_the_caller_knows_waits_though_the_agent_is_at_work(self) -> None:
        """The chat asks "Allow this command?": only the served board knows (the link to VS Code); it passes the names."""
        self.new("ask")
        self.assertTrue(tasklife.at_work(self.root, self.data("ask")))
        self.assertEqual(tasklife.offwork(self.root, interactive=True)["left_work"], ["ask"])
        found = tasklife.offwork(self.root, interactive=True, waiting={"ask"})
        self.assertEqual((found["paused"], found["left"]), (["ask"], []))
        self.new("chat", session=S2)
        with mock.patch.object(tasklife, "at_work", return_value=False):  # the hook log says it is not at work; the board's chat says it is: the board's word wins
            found = tasklife.offwork(self.root, interactive=True, working={"chat"})
        self.assertEqual((found["paused"], found["left_work"]), ([], ["chat"]))
        self.assertTrue(tasklife.waits_for_person("stopped"))
        self.assertFalse(tasklife.waits_for_person("go-plan") or tasklife.waits_for_person(""))

    def test_the_board_answer_has_no_command_and_cuts_long_lists(self) -> None:
        names = [f"task-number-{n}" for n in range(30)]
        result = {"paused": names[:7], "left_work": names, "left_autorun": ["x"], "resumed": names[:3], "still_paused": names}
        for language in ("en", "zh"):
            with mock.patch.dict(os.environ, {messages.ENVIRONMENT: language}):
                messages.reset()
                self.addCleanup(messages.reset)
                for action in ("offwork", "onwork"):
                    said = tasklife.board_said(action, result)
                    self.assertNotIn("harness ", said["text"] + said["tip"])
                    self.assertNotIn("task onwork", said["text"] + said["tip"])
                    self.assertNotIn("task-number-10", said["text"])
                    self.assertIn("task-number-29", said["tip"])
                    self.assertLess(len(said["text"]), 400)

    def test_offwork_and_onwork_are_the_persons(self) -> None:
        self.new()
        self.stop()
        for command in ("offwork", "onwork"):
            result = self.cli("task", command)
            self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.data().get("paused"))

    def test_time_aside_is_not_counted_as_waiting(self) -> None:
        self.new()
        first = self.prompt_times()[0]
        later = first + timedelta(seconds=400)
        path = self.root / BASE / "job" / ".task" / "task.json"
        data = self.data()
        for what, after in (("pause", 100), ("unpause", 350)):
            data["events"].append({"at": (first + timedelta(seconds=after)).isoformat(), "round": 1, "what": what, "detail": ""})
        path.write_text(json.dumps(data), encoding="utf-8")
        log = self.root / ".harness" / "runtime" / "logs" / "vscode" / f"{S1}.jsonl"
        rows = self.session_log(S1)
        extra = {**rows[0], "at": later.isoformat(), "kind": "task", "task": f"{BASE}/job"}
        log.write_text("\n".join(json.dumps(item) for item in rows + [extra]) + "\n", encoding="utf-8")
        self.copilot_record(S1, one_prompt(first, 10, 1, 40000) + one_prompt(later, 20, 2, 41000))
        info = taskinsight.of_task(self.root, f"{BASE}/job")
        self.assertEqual((round(info["totals"]["waiting_s"]), round(info["totals"]["paused_s"])), (100, 250))  # 90 s between the prompts and 5 s of approval in each (W9-03)
        self.assertIn("paused", [item["kind"] for item in info["findings"]])

    def test_time_closed_is_not_counted_as_waiting(self) -> None:
        # W9-05: the hours a task lay closed counted as "waiting for you" after a reopen. The close and the reopen are written by their own code; only their times are moved
        from modules.task import taskreopen

        self.new()
        first = self.prompt_times()[0]
        later = first + timedelta(seconds=9200)
        self.cli_json("task", "close", "--task", "job")
        taskreopen.reopen(self.root, f"{BASE}/job")
        path = self.root / BASE / "job" / ".task" / "task.json"
        data = self.data()
        moved = {"close": first + timedelta(seconds=100), "reopen": first + timedelta(seconds=9000)}
        for event in data["events"]:
            if event["what"] in moved:
                event["at"] = moved[event["what"]].isoformat()
        path.write_text(json.dumps(data), encoding="utf-8")
        log = self.root / ".harness" / "runtime" / "logs" / "vscode" / f"{S1}.jsonl"
        rows = self.session_log(S1)
        extra = {**rows[0], "at": later.isoformat(), "kind": "task", "task": f"{BASE}/job"}
        log.write_text("\n".join(json.dumps(item) for item in rows + [extra]) + "\n", encoding="utf-8")
        self.copilot_record(S1, one_prompt(first, 10, 1, 40000) + one_prompt(later, 20, 2, 41000))
        info = taskinsight.of_task(self.root, f"{BASE}/job")
        self.assertEqual((round(info["totals"]["waiting_s"]), round(info["totals"]["paused_s"])), (40 + 200 + 2 * 5, 0))  # 40 s to the close, and 200 s from the reopen to the next prompt; 8,900 s closed are neither. 5 s in each prompt waited for an approval: the person's time too (W9-03)
        self.assertEqual(round(info["prompts"][0]["waited_after_s"]), 240, "the window of the board in numbers reads this one")
        self.assertEqual(taskinsight.closed_spans([(1.0, "close"), (5.0, "reopen"), (9.0, "close")]), [(1.0, 5.0), (9.0, float("inf"))])


class TextBoardTests(BoardCase):
    def test_the_table_is_text_with_the_waiting_task_marked(self) -> None:
        self.new("alpha")
        self.new("beta", "dev", session=S2)
        self.stop(S1)
        completed = self.cli("task", "list", "--text")
        self.assertEqual(completed.returncode, 0, completed.stderr)
        lines = completed.stdout.splitlines()
        self.assertIn("进行中 2  等你 1", lines[0])
        self.assertTrue(lines[3].startswith("! alpha"), completed.stdout)
        self.assertIn("等你", lines[3])
        self.assertTrue(lines[4].startswith("  beta"))
        with self.assertRaises(ValueError):
            json.loads(completed.stdout)

    def test_no_tasks(self) -> None:
        self.assertIn("暂无任务。", self.cli("task", "list", "--text").stdout)

    def test_columns_line_up_with_chinese_text(self) -> None:
        self.assertEqual((taskboard.width("ab"), taskboard.width("任务"), taskboard.pad("任", 4)), (2, 4, "任  "))

    def test_watch_draws_again_and_ends(self) -> None:
        self.new()
        out = io.StringIO()
        result = taskboard.watch(self.root, False, 1, out=out, rounds=2)
        self.assertEqual(result, {"_text": ""})
        self.assertEqual(out.getvalue().count("任务看板"), 2)
        self.assertIn("Ctrl+C", out.getvalue())


class InsightTests(BoardCase):
    # W9-03 / W9-04, the walk's clean case (test/W9/T-table.txt): the hook log of a Copilot CLI chat, seconds after the first prompt. A curl held by the gate (no end row), two laps of
    # `harness wait --approval` (240.3 s and 18.5 s), the end of the turn; 18.3 s later the next turn's session start and prompt, 4.7 s of work.
    WALK = (("UserPromptSubmit", 0.0), ("PreToolUse", 5.0), ("PreToolUse", 6.8), ("PostToolUse", 247.1), ("PreToolUse", 247.9), ("PostToolUse", 266.4), ("Stop", 272.98),
            ("SessionStart", 290.9), ("UserPromptSubmit", 291.3), ("Stop", 296.0))

    def walk_log(self, marked: bool = True) -> None:
        """The rows as the hook writes them (the hook runs), at the walk's times. `marked` False: a log written before the wait calls were marked (`waits`), as the walk's was."""
        self.new()
        term = lambda command: {"command": command, "explanation": "t", "isBackground": False}  # noqa: E731
        curl, wait = "curl -sL --max-time 20 https://example.com/rates", ".harness/bin/harness wait --approval W-8375E84E"
        self.hook({**payload("PreToolUse", S1, tool_name="run_in_terminal", tool_input=term(curl)), "cwd": str(self.root.resolve())})
        for _lap in range(2):
            self.hook({**payload("PreToolUse", S1, tool_name="run_in_terminal", tool_input=term(wait)), "cwd": str(self.root.resolve())})
            self.hook({**payload("PostToolUse", S1, tool_name="run_in_terminal", tool_input=term(wait), tool_result={"result_type": "success", "text_result_for_llm": "no answer yet"}), "cwd": str(self.root.resolve())})
        self.stop()
        self.hook(payload("SessionStart", S1))
        self.prompt()
        self.stop()
        path = self.root / ".harness" / "runtime" / "logs" / "vscode" / f"{S1}.jsonl"
        rows = self.session_log(S1)
        self.assertEqual([row["event"] for row in rows], [event for event, _at in self.WALK])
        self.assertEqual(rows[1]["decision"], "deny", "the curl is held or refused: it never runs")
        self.assertEqual([bool(row.get("waits")) for row in rows[2:6]], [True] * 4, "the wait's rows are marked")
        start = datetime.fromisoformat(rows[0]["at"])
        for row, (_event, seconds) in zip(rows, self.WALK):
            row["at"] = (start + timedelta(seconds=seconds)).isoformat()
            if not marked:
                row.pop("waits", None)
        path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")

    def test_the_wait_for_the_person_is_waiting_not_agent_work_in_the_hook_log(self) -> None:
        """W9-03: shown were "Agent time 4 min 56 s, Waited for you 0 s" for about 24 s of work: the wait call and the gap to the next turn counted as working."""
        self.walk_log()
        info = taskinsight.of_task(self.root, f"{BASE}/job")
        totals = info["totals"]
        self.assertEqual((info["source"], totals["prompts"]), ("hook-log", 2))
        self.assertEqual((round(totals["active_s"], 1), round(totals["approval_s"], 1), round(totals["waiting_s"], 1)), (18.9, 258.8, 277.1))
        self.assertEqual([round(entry["active_s"], 1) for entry in info["prompts"]], [14.2, 4.7])
        self.assertEqual(round(info["prompts"][0]["waited_after_s"], 1), 18.3)
        brief = taskinsight.brief(info)  # the head of the task page and the list row
        self.assertEqual((brief["active_s"], brief["waiting_s"]), (totals["active_s"], totals["waiting_s"]))
        self.assertEqual(taskinsight.for_agent(info)["totals"]["active_s"], totals["active_s"])
        self.assertLessEqual(sum(tool["total_s"] for tool in info["tools"]), info["span"]["wall_s"])

    def test_a_held_call_with_no_end_row_does_not_shift_the_time_of_the_calls_after_it(self) -> None:
        """W9-04: "Bash 8 min 45 s, longest 4 min 20 s" in a span of 4 min 56 s: the held call's start was paired with the next call's end, and every later pair moved by one."""
        self.walk_log(marked=False)
        info = taskinsight.of_task(self.root, f"{BASE}/job")
        (tool,) = info["tools"]
        self.assertEqual((tool["calls"], round(tool["total_s"], 1), round(tool["max_s"], 1)), (3, 258.8, 240.3))
        self.assertLessEqual(tool["total_s"], info["span"]["wall_s"])
    def test_from_the_hook_log_alone_there_is_time_and_no_usage(self) -> None:
        self.new()
        self.hook(payload("PreToolUse", S1, tool_name="view", tool_input={"path": "/workspace/a"}))
        self.hook(payload("PostToolUse", S1, tool_name="view", tool_input={"path": "/workspace/a"}, tool_result={"result_type": "success"}))
        self.stop()
        self.prompt()
        info = taskinsight.of_task(self.root, f"{BASE}/job")
        self.assertEqual((info["source"], info["totals"]["prompts"], info["totals"]["aiu"], info["totals"]["model_s"]), ("hook-log", 2, None, None))
        self.assertEqual([tool["name"] for tool in info["tools"]], ["view"])
        self.assertIn("no_usage", [item["kind"] for item in info["findings"]])
        self.assertEqual(info["prompts"][0]["stage"], "doing")

    def test_copilots_record_gives_the_split_and_the_usage(self) -> None:
        self.new()  # in the first prompt of S1
        self.prompt()
        first, second = self.prompt_times()
        # the context is the largest prompt the main agent sent (an `inputTokens`), not what a checkpoint says (A2): a record with no model call has none
        calls = lambda start, tokens: [row("session.usage_record", start, 59, usage={"model": "m1", "inputTokens": tokens, "outputTokens": 10, "interactionType": "conversation-agent"})]  # noqa: E731
        self.copilot_record(S1, one_prompt(first, 10, 1, 40000) + calls(first, 40000) + one_prompt(second, 30, 2, 70000) + calls(second, 70000))
        info = taskinsight.of_task(self.root, f"{BASE}/job")
        totals = info["totals"]
        self.assertEqual((info["source"], totals["prompts"], totals["aiu"], totals["premium_requests"], totals["subagent_tokens"]), ("copilot-events", 2, 30.0, 2.0, 6000.0))
        self.assertEqual((round(totals["active_s"]), round(totals["model_s"]), round(totals["approval_s"]), round(totals["subagent_s"]), round(totals["tool_s"])), (110, 56, 10, 24, 30))  # W9-03: the 10 s of approval are not working
        self.assertEqual((totals["context_tokens_first"], totals["context_tokens_max"], totals["failed_tool_calls"]), (40000, 70000, 2))
        self.assertEqual(info["prompts"][1]["aiu"], 20.0)
        kinds = [item["kind"] for item in info["findings"]]
        self.assertIn("dear_prompt", kinds)
        self.assertIn("context", kinds)
        self.assertNotIn("no_usage", kinds)
        # the start of what was typed is on the page for the person; what an agent is given holds none of it
        self.assertEqual(info["prompts"][0]["text"], SECRET)
        self.assertNotIn(SECRET, json.dumps(taskinsight.for_agent(info, detail=True), ensure_ascii=False))
        self.assertNotIn("slowest_prompts", taskinsight.for_agent(info))
        self.assertNotIn("command", json.dumps(info))  # a tool's arguments are never read

    def test_a_compaction_is_counted_marked_on_its_prompt_and_told(self) -> None:
        self.new()
        self.prompt()
        first, second = self.prompt_times()
        later = one_prompt(second, 30, 2, 30000)
        self.copilot_record(S1, one_prompt(first, 10, 1, 80000) + later[:-1] + compacted(second, 61) + later[-1:])
        info = taskinsight.of_task(self.root, f"{BASE}/job")
        self.assertEqual(info["totals"]["compactions"], 1)
        self.assertEqual((info["prompts"][0]["compactions"], info["prompts"][1]["compactions"][0]["after"]), ([], 28273))
        told = next(item["text"] for item in info["findings"] if item["kind"] == "compacted")
        self.assertIn("80,222 → 28,273", told)
        shown = json.dumps(taskinsight.for_agent(info, detail=True), ensure_ascii=False)
        self.assertNotIn(SECRET, shown)
        self.assertIn('"compactions": 1', shown)

    def test_a_compact_of_the_person_is_a_line_of_the_report_but_not_one_of_its_prompts(self) -> None:
        """1.6.113: a /compact has no hook prompt, so it was merged into the prompt before it; now it is a line of its own, counted apart."""
        self.new()
        (first,) = self.prompt_times()
        manual = [row("session.compaction_start", first, 70, currentTokens=52000), row("session.compaction_complete", first, 82, success=True, messagesRemoved=14),
                  row("session.usage_checkpoint", first, 83, totalNanoAiu=int(12e9), totalPremiumRequests=2)]
        self.copilot_record(S1, one_prompt(first, 10, 1, 40000) + manual)
        info = taskinsight.of_task(self.root, f"{BASE}/job")
        totals = info["totals"]
        self.assertEqual((totals["prompts"], totals["compacts"], totals["compactions"], totals["aiu"]), (1, 1, 1, 12.0))
        self.assertEqual([(item["text"] == "/compact", item["compact"], item["aiu"]) for item in info["prompts"]], [(False, False, 10.0), (True, True, 2.0)])
        self.assertEqual(round(info["prompts"][1]["active_s"]), 12)

    def test_the_cache_is_summed_listed_and_told_when_it_ran_out(self) -> None:
        self.new()
        self.prompt()
        first, second = self.prompt_times()
        one, two = one_prompt(first, 10, 1, 40000), one_prompt(second, 30, 2, 70000)
        self.copilot_record(S1, one[:-1] + [called(first, 10, 30000, 0, 29000), called(first, 40, 31000, 29000, 2000, lives=20)] + one[-1:]
                            + two[:-1] + [called(second, 100, 40000, 800, 39000)] + two[-1:])  # after the cache of the call before had run out (it lived 20 s)
        info = taskinsight.of_task(self.root, f"{BASE}/job")
        totals = info["totals"]
        self.assertEqual((totals["cache_input_tokens"], totals["cache_read_tokens"], totals["cache_write_tokens"]), (101000, 29800, 70000))
        self.assertEqual((totals["cache_cold_calls"], totals["cache_cold_write_tokens"]), (1, 39000))
        self.assertEqual([(call["n"], call["state"], call["life_s"]) for call in info["cache"]["calls"]], [(1, "first", 300), (1, "warm", 20), (2, "expired", 300)])
        self.assertEqual(info["cache"]["calls_total"], 3)
        self.assertIn("cache_expired", [item["kind"] for item in info["findings"]])
        self.assertNotIn("life_s", json.dumps(taskinsight.for_agent(info, detail=True)))  # an agent gets the totals, not every call

    def test_without_cache_numbers_there_is_no_cache_total_and_no_finding(self) -> None:
        self.new()
        self.copilot_record(S1, one_prompt(self.prompt_times()[0], 10, 1, 40000))
        info = taskinsight.of_task(self.root, f"{BASE}/job")
        self.assertEqual((info["totals"]["cache_input_tokens"], info["cache"]["calls"]), (None, []))
        self.assertNotIn("cache_expired", [item["kind"] for item in info["findings"]])

    def test_the_start_of_a_prompt_is_cut_and_can_be_switched_off(self) -> None:
        self.assertEqual(copilot_events.start_of("  一句  很长的\n话 " + "长" * 60, 10), "一句 很长的 话 长…")
        self.assertEqual(copilot_events.start_of("x", 0), "")
        self.new()
        first = self.prompt_times()[0]
        self.copilot_record(S1, one_prompt(first, 10, 1, 40000))
        (self.root / ".harness" / "policies" / "task.override.json").write_text(json.dumps({"report": {"prompt_chars": 0}}), encoding="utf-8")
        info = taskinsight.of_task(self.root, f"{BASE}/job")
        self.assertEqual(info["prompts"][0]["text"], "")
        self.assertNotIn(SECRET, json.dumps(info, ensure_ascii=False))

    def test_the_board_offers_the_commands_for_what_a_task_waits_for(self) -> None:
        def names(**row):
            return [item["action"] for item in taskboard.actions({"name": "job", "status": "open", "waiting_why": "", "paused_since": "", **row})]
        self.assertEqual(names(waiting_why="plan"), ["approve-plan", "pause"])
        self.assertEqual(names(waiting_why="promote"), ["approve-promote", "pause"])
        self.assertEqual(names(waiting_why="review"), ["review extend", "review waive", "pause"])
        self.assertEqual(names(paused_since="2026-10-16T10:00:00+00:00"), ["resume"])
        self.assertEqual(names(status="closed"), [])
        command = taskboard.actions({"name": "job", "status": "open", "waiting_why": "plan", "paused_since": ""})[0]["command"]
        self.assertTrue(command.endswith(" task approve-plan --task job"))

    def test_a_prompt_keeps_300_characters_and_the_page_shows_them_on_hover(self) -> None:
        self.assertEqual(taskinsight.prompt_chars(self.root), 300)
        self.assertEqual(len(copilot_events.start_of("a" * 400, taskinsight.prompt_chars(self.root))), 301)  # and the …
        page = (Path(taskinsight.__file__).parent / "web" / "task.js").read_text(encoding="utf-8")
        self.assertIn('t("report.prompt.text") + t("board.colon") + text', page)  # the start of the prompt is the hover of its line

    def test_the_wait_between_two_prompts_is_the_persons_time(self) -> None:
        self.new()
        first = self.prompt_times()[0]
        later = first + timedelta(seconds=400)
        log = self.root / ".harness" / "runtime" / "logs" / "vscode" / f"{S1}.jsonl"
        rows = self.session_log(S1)
        extra = {**rows[0], "at": later.isoformat(), "kind": "task", "task": f"{BASE}/job"}
        log.write_text("\n".join(json.dumps(item) for item in rows + [extra]) + "\n", encoding="utf-8")
        self.copilot_record(S1, one_prompt(first, 10, 1, 40000) + one_prompt(later, 20, 2, 41000))
        info = taskinsight.of_task(self.root, f"{BASE}/job")
        self.assertEqual(round(info["totals"]["waiting_s"]), 350)  # 340 s between the prompts and 5 s of approval in each (W9-03: the person's time)
        self.assertEqual((info["waits"][0]["after_prompt"], info["waits"][0]["reason"]), (1, "reply"))
        self.assertEqual(info["findings"][0]["kind"], "waiting")

    def test_the_wait_between_two_sessions_of_one_task_counts_too(self) -> None:
        # A person who opens a new chat for the same task was away in between; that time is the person's, as inside one chat.
        self.new()
        first = self.prompt_times()[0]
        later = first + timedelta(seconds=400)
        self.cli_json("task", "open", "job", "--session-id", S2)
        log = self.root / ".harness" / "runtime" / "logs" / "vscode" / f"{S2}.jsonl"
        rows = self.session_log(S2)
        extra = {**rows[0], "at": later.isoformat(), "kind": "task", "task": f"{BASE}/job"}
        log.write_text("\n".join(json.dumps(item) for item in rows + [extra]) + "\n", encoding="utf-8")
        self.copilot_record(S1, one_prompt(first, 10, 1, 40000))
        self.copilot_record(S2, one_prompt(later, 20, 2, 41000))
        info = taskinsight.of_task(self.root, f"{BASE}/job")
        self.assertEqual(round(info["totals"]["waiting_s"]), 350)  # 340 s between the prompts and 5 s of approval in each (W9-03)
        self.assertEqual((info["waits"][0]["after_prompt"], info["waits"][0]["reason"]), (1, "reply"))

    def test_a_message_copilot_queued_itself_goes_on_with_the_prompt_before_it(self) -> None:
        self.new()
        first = self.prompt_times()[0]
        self.copilot_record(S1, one_prompt(first, 10, 1, 40000) + one_prompt(first + timedelta(seconds=70), 15, 1, 41000))
        info = taskinsight.of_task(self.root, f"{BASE}/job")
        self.assertEqual((info["totals"]["prompts"], round(info["totals"]["active_s"]), info["totals"]["aiu"]), (1, 120, 15.0))  # 130 s with 10 s of approval in it (W9-03: not working)

    def test_prompts_before_the_task_and_of_another_task_are_not_counted(self) -> None:
        self.prompt()  # a second prompt with no task
        self.new("one")
        self.prompt()
        self.new("two")
        self.prompt()
        one, two = (taskinsight.of_task(self.root, f"{BASE}/{name}")["totals"]["prompts"] for name in ("one", "two"))
        self.assertEqual((one, two), (2, 2))  # the prompt that opened it and the one after; `two` was opened in a prompt of `one`

    def test_the_policy_switch_keeps_copilots_record_unread(self) -> None:
        self.new()
        self.copilot_record(S1, one_prompt(self.prompt_times()[0], 10, 1, 40000))
        self.assertEqual(taskinsight.of_task(self.root, f"{BASE}/job")["source"], "copilot-events")
        path = self.root / ".harness" / "policies" / "task.json"
        policy = json.loads(path.read_text(encoding="utf-8"))
        policy["report"] = {"copilot_events": False}
        path.write_text(json.dumps(policy), encoding="utf-8")
        self.assertEqual(taskinsight.of_task(self.root, f"{BASE}/job")["source"], "hook-log")

    def test_the_time_aside_is_not_counted_in_a_wait_told_from_a_file(self) -> None:
        """Company laptop: the plan waited from 18:11, the task was paused 19:04 and taken back 11:34; the page said 17 h 23 min."""
        now = datetime.now(timezone.utc)
        at = lambda hours: (now - timedelta(hours=hours)).isoformat()  # noqa: E731
        data = {"events": [{"what": "pause", "at": at(16.4)}, {"what": "unpause", "at": at(0.4)}]}
        waited = tasklife.waited_since(data, at(17.4))
        self.assertAlmostEqual(waited / 3600, 1.4, places=2)
        self.assertAlmostEqual(tasklife.waited_since({"events": []}, at(2)) / 3600, 2, places=2)
        self.assertAlmostEqual(tasklife.waited_since({"events": [{"what": "pause", "at": at(20)}, {"what": "unpause", "at": at(19)}]}, at(2)) / 3600, 2, places=2, msg="a pause before the wait")

    def test_the_stage_follows_the_tasks_events(self) -> None:
        events = [(10.0, "start", ""), (15.0, "confirm-req", ""), (20.0, "approve-plan", ""), (30.0, "review-start", "round-001"), (33.0, "review", "round-001 FAIL"),
                  (36.0, "review-start", "round-002"), (38.0, "review", "round-002 PASS"), (40.0, "promote-dry-run", ""), (50.0, "promote", "feature/x"), (60.0, "new-round", "")]
        found = [taskinsight.stage_at(events, moment, "dev") for moment in (12, 17, 25, 31, 34, 37, 39, 45, 55, 65)]
        self.assertEqual(found, ["requirement", "plan", "developing", "check", "developing", "check", "check", "writeback", "done", "requirement"])
        self.assertEqual(taskinsight.stage_at(events, 25, "rca"), "doing")
        self.assertEqual(taskinsight.stage_label("check"), messages.text("stage.check"))

    def test_the_stage_table_sums_each_stage_in_the_order_reached(self) -> None:
        prompts = [
            {"n": 1, "stage": "requirement", "active_s": 10.0, "aiu": 1.0, "tool_calls": 3, "failed_tool_calls": 1, "denied": 0, "held": 0, "subagents": 0, "model_s": 6.0, "subagent_s": 0.0, "input_tokens": 100, "output_tokens": 5},
            {"n": 2, "stage": "check", "active_s": 20.0, "aiu": 2.0, "tool_calls": 2, "failed_tool_calls": 0, "denied": 0, "held": 0, "subagents": 1, "model_s": 8.0, "subagent_s": 7.0, "input_tokens": 200, "output_tokens": 9},
            {"n": 3, "stage": "requirement", "active_s": 5.0, "aiu": 0.5, "tool_calls": 1, "failed_tool_calls": 0, "denied": 0, "held": 0, "subagents": 0, "model_s": None, "subagent_s": None, "input_tokens": None, "output_tokens": None},
        ]
        rows = taskinsight.stage_table(prompts, {"active_s": 35.0, "aiu": 3.5})
        self.assertEqual([row["stage"] for row in rows], ["requirement", "check"])
        first = rows[0]
        self.assertEqual((first["prompts"], first["active_s"], first["tool_calls"], first["failed_tool_calls"], first["model_s"], first["input_tokens"]), (2, 15.0, 4, 1, 6.0, 100))
        self.assertEqual((rows[1]["subagents"], rows[1]["subagent_s"]), (1, 7.0))
        self.assertIsNone(taskinsight.stage_table(prompts[2:], {"active_s": 5.0, "aiu": 0.5})[0]["input_tokens"], "the hook log alone has no tokens")

    def parts(self, marked, docs=(), prompts=((0.0, 600.0),)):
        points = taskinsight.timeline(sorted(marked), sorted(docs), [start for start, _end in prompts])
        return [[(stage, start, stop) for stage, start, stop in taskinsight.prompt_parts({"at": start, "end": end}, lambda moment: taskinsight.stage_of_point(points, moment), [at for at, _stage in points])]
                for start, end in prompts]

    def test_a_prompt_that_runs_through_stages_is_cut_where_the_stage_changed(self) -> None:
        """1.6.109: a prompt used to count whole in the stage it ended in, so a stage it ran through was 0."""
        confirmed_in_the_turn = self.parts([(0.0, "start", ""), (250.0, "confirm-req", "abc")])
        self.assertEqual(confirmed_in_the_turn, [[("requirement", 0.0, 250.0), ("plan", 250.0, 600.0)]])  # was all plan
        both_in_one_turn = self.parts([(0.0, "start", ""), (700.0, "confirm-req", "abc"), (700.0, "approve-plan", "")], [(240.0, "plan"), (245.0, "req")])
        self.assertEqual(both_in_one_turn, [[("requirement", 0.0, 240.0), ("plan", 240.0, 600.0)]])  # was all requirement; REQ.md drafted beside PLAN.md does not go back
        dry_run_at_the_end = self.parts([(-10.0, "approve-plan", ""), (590.0, "promote-dry-run", "")])
        self.assertEqual(dry_run_at_the_end, [[("developing", 0.0, 590.0), ("writeback", 590.0, 600.0)]])  # was all writeback
        new_round = self.parts([(-50.0, "promote", "feature/x"), (100.0, "new-round", "")])
        self.assertEqual(new_round, [[("requirement", 0.0, 600.0)]])  # the time before the new round opened is its work, not done

    def test_the_requirement_comes_back_when_it_changes_after_it_was_settled(self) -> None:
        prompts = ((0.0, 100.0), (200.0, 300.0), (400.0, 500.0), (600.0, 700.0))
        events = [(0.0, "start", ""), (150.0, "confirm-req", "a"), (160.0, "approve-plan", "")]
        docs = [(50.0, "req"), (80.0, "plan"), (450.0, "req"), (650.0, "plan")]
        found = self.parts(events, docs, prompts)
        self.assertEqual([[stage for stage, _start, _stop in parts] for parts in found], [["requirement", "plan"], ["developing"], ["developing", "requirement"], ["requirement", "plan"]])
        unconfirmed = self.parts([(0.0, "start", "")], [(50.0, "plan"), (450.0, "req")], ((0.0, 100.0), (400.0, 500.0)))
        self.assertEqual([[stage for stage, _start, _stop in parts] for parts in unconfirmed], [["requirement", "plan"], ["plan", "requirement"]])  # the plan was shown, then the person changed what they want

    def test_the_numbers_of_a_prompt_go_to_the_part_they_happened_in(self) -> None:
        prompt = {"at": 0.0, "end": 100.0, "aiu": 10.0, "input_tokens": 400, "output_tokens": 100, "thinks": [{"at": 5.0, "seconds": 10.0}, {"at": 60.0, "seconds": 30.0}],
                  "tools": [{"at": 10.0, "ok": True}, {"at": 70.0, "ok": False, "verdict": "failed"}, {"ok": True}], "subagents": [{"at": 80.0, "seconds": 15.0}],
                  "spends": [{"at": 20.0, "input_tokens": 300, "output_tokens": 50}, {"at": 90.0, "input_tokens": 100, "output_tokens": 50}, {"at": 99.0, "aiu": 10.0, "rest": True}]}
        entry = {"n": 1, "active_s": 100.0, "model_s": 40.0, "subagent_s": 15.0}
        first, second = taskinsight.shares(prompt, entry, [("requirement", 0.0, 40.0), ("plan", 40.0, 100.0)])
        self.assertEqual((first["active_s"], first["model_s"], first["tool_calls"], first["input_tokens"]), (40.0, 10.0, 1, 300))
        self.assertEqual((second["model_s"], second["tool_calls"], second["failed_tool_calls"], second["subagents"], second["subagent_s"]), (30.0, 2, 1, 1, 15.0))  # a tool with no moment goes to the larger part
        self.assertAlmostEqual(first["aiu"], 7.0)  # by the model calls (350 of 500 tokens), not by the checkpoint at the end of the turn
        self.assertAlmostEqual(first["aiu"] + second["aiu"], 10.0)
        prompt["spends"] = [{"at": 20.0, "aiu": 2.0}, {"at": 90.0, "aiu": 7.0}, {"at": 99.0, "aiu": 1.0, "rest": True}]  # each model call's own credits (copilot_events CREDITS)
        first, second = taskinsight.shares(prompt, entry, [("requirement", 0.0, 40.0), ("plan", 40.0, 100.0)])
        self.assertAlmostEqual(first["aiu"], 2.0)
        self.assertAlmostEqual(second["aiu"], 8.0)

    def test_the_writes_of_req_and_plan_come_from_the_hook_and_from_copilots_record(self) -> None:
        data = {"doc_writes": [{"at": "2026-11-04T10:00:00+00:00", "doc": "req"}, {"at": "bad", "doc": "plan"}]}
        moment = copilot_events.seconds("2026-11-04T10:00:00+00:00")
        prompts = [{"docs": [{"at": moment + 1, "doc": "req", "task": "Job"}, {"at": moment + 30, "doc": "plan", "task": "job"}, {"at": moment + 40, "doc": "plan", "task": "other"}]}]
        self.assertEqual(taskinsight.task_doc_writes(data, prompts, "job"), [(moment, "req"), (moment + 30, "plan")])  # the same write seen twice counts once; another task's is not this one's
        self.assertEqual(copilot_events.task_docs("create", {"path": "/w/.workspace/sandbox/tasks/job/PLAN.md", "file_text": "x"}), [{"doc": "plan", "task": "job"}])
        self.assertEqual(copilot_events.task_docs("apply_patch", {"input": "*** Update File: C:\\w\\tasks\\job\\REQ.md\n"}), [{"doc": "req", "task": "job"}])
        self.assertEqual(copilot_events.task_docs("view", {"path": "/w/tasks/job/REQ.md"}), [])  # a read is no write
        self.assertEqual(copilot_events.task_docs("str_replace_editor", {"command": "view", "path": "/w/tasks/job/REQ.md"}), [])

    def test_the_prompt_that_writes_back_is_still_the_write_back(self) -> None:
        events = [(10.0, "promote-dry-run", ""), (20.0, "promote", "feature/x")]
        self.assertEqual(taskinsight.prompt_stage(events, {"at": 15.0, "end": 25.0}, "dev", ()), "writeback")
        self.assertEqual(taskinsight.prompt_stage(events, {"at": 30.0, "end": 35.0}, "dev", ()), "done")

    def test_a_test_task_is_at_the_environment_it_handed_or_recorded(self) -> None:
        events = [(10.0, "start", ""), (20.0, "handoff", "tests DEV: run the guide"), (30.0, "test-record", "DEV run 1 FAIL"), (40.0, "test-record", "DEV run 2 PASS"),
                  (50.0, "test-record", "IST run 1 PASS"), (60.0, "close", "")]
        found = [taskinsight.stage_at(events, moment, "test", ("DEV", "IST")) for moment in (15, 25, 35, 45, 55, 65)]
        self.assertEqual(found, ["guide", "env:DEV", "env:DEV", "env:IST", "done", "done"])
        self.assertEqual(taskinsight.stage_label("env:IST"), "IST")

    def test_lengths_of_time_are_words(self) -> None:
        self.assertEqual([taskinsight.clock(value) for value in (None, 5.4, 200, 7500, 100000)], ["-", "5 秒", "3 分 20 秒", "2 小时 5 分", "1 天 3 小时"])


class PageTests(BoardCase):
    def test_task_report_writes_the_page_next_to_the_markdown(self) -> None:
        self.new()
        self.copilot_record(S1, one_prompt(self.prompt_times()[0], 10, 1, 40000))
        result = self.cli_json("task", "report")
        self.assertEqual((result["report"], result["analysis"]), (".workspace/reports/tasks/job/report.md", ".workspace/reports/tasks/job/report.html"))
        self.assertEqual(result["insight"]["totals"]["aiu"], 10.0)
        self.assertTrue(result["insight"]["findings"])
        text = (self.root / result["analysis"]).read_text(encoding="utf-8")
        self.assertIn("<title>任务分析：job</title>", text)
        data = page_data(text)
        self.assertEqual((data["info"]["name"], data["info"]["totals"]["aiu"], data["text"]["insight.part.model"]), ("job", 10.0, "模型思考"))
        for banned in ("http://", "https://", " src="):  # everything is in the file; nothing is fetched
            self.assertNotIn(banned, text.replace("http://www.w3.org/2000/svg", ""))
        self.assertIn(SECRET, text)  # the page shows the person the start of each prompt
        printed = self.cli("task", "report", "--task", "job").stdout
        self.assertNotIn(SECRET, printed)  # what the command prints is what an agent reads
        self.assertEqual(printed.count("\n"), 1)  # and it is not indented
        self.assertIn("slowest_prompts", self.cli_json("task", "report", "--task", "job", "--detail")["insight"])

    def test_close_writes_the_page_too(self) -> None:
        self.new()
        self.cli_json("task", "close")
        self.assertTrue((self.root / ".workspace/reports/tasks/job/report.html").is_file())

    def test_the_reports_of_a_task_are_in_its_own_folder_and_the_files_of_before_are_removed(self) -> None:
        self.new()
        reports = self.root / ".workspace/reports"
        reports.mkdir(parents=True, exist_ok=True)
        for old in ("task-job.md", "task-job.html", "task-other.md"):
            (reports / old).write_text("old", encoding="utf-8")
        self.cli_json("task", "report")
        self.assertEqual(sorted(path.name for path in (reports / "tasks/job").iterdir()), ["report.html", "report.md"])
        self.assertEqual(sorted(path.name for path in reports.iterdir() if path.is_file() and path.name != ".gitkeep"), ["task-other.md"])

    def test_a_task_with_no_log_still_gets_a_page(self) -> None:
        self.new()
        for path in (self.root / ".harness" / "runtime" / "logs" / "vscode").glob("*.jsonl"):
            path.unlink()
        result = self.cli_json("task", "report")
        self.assertEqual(result["insight"]["source"], "none")
        self.assertEqual(page_data((self.root / result["analysis"]).read_text(encoding="utf-8"))["info"]["prompts"], [])

    def new_under_a_name_the_command_refuses(self, name: str) -> None:
        """`task new` no longer takes these names (a terminal would read them), but a folder can come from an older copy: the page must still hold."""
        self.new("plain")
        (self.root / BASE / "plain").rename(self.root / BASE / name)
        path = self.root / BASE / name / ".task" / "task.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data.update(task=f"{BASE}/{name}", name=name)
        path.write_text(json.dumps(data), encoding="utf-8")

    def test_an_ampersand_in_a_name_is_escaped(self) -> None:
        name = "a&amp;c&lt;b"  # the one markup character every file system takes in a folder name
        self.new_under_a_name_the_command_refuses(name)
        text = (self.root / self.cli_json("task", "report")["analysis"]).read_text(encoding="utf-8")
        self.assertIn("<title>任务分析：a&amp;amp;c&amp;lt;b</title>", text)
        self.assertEqual(page_data(text)["info"]["name"], name)

    @unittest.skipIf(os.name == "nt", "Windows takes no < or > in a folder name, so a task with such a name cannot exist there")
    def test_a_name_cannot_become_markup(self) -> None:
        name = "a<script><b>&c<!--"
        self.new_under_a_name_the_command_refuses(name)
        text = (self.root / self.cli_json("task", "report")["analysis"]).read_text(encoding="utf-8")
        self.assertIn("<title>任务分析：a&lt;script&gt;&lt;b&gt;&amp;c&lt;!--</title>", text)
        self.assertEqual((text.count("<script"), text.count("</script>")), (3, 3))  # the theme, the data, the page
        self.assertNotIn("<b>", text)
        self.assertEqual(page_data(text)["info"]["name"], name)

    def test_the_board_page_has_the_lobby_and_its_own_style(self) -> None:
        page = taskhtml.board_page([], "2026-10-20T00:00:00+00:00", 5)
        for mark in ("const Lobby = (function", ".lb-scene{", ".rb-ribbon{", "function stateTag", "function pulse(entry)", "function leave(entry)", "lb-acts", ".lb-card.on{opacity:1;visibility:visible;transform:none;pointer-events:auto", "board.state.unheld", "board.lobby.zone.left", ".tag.lost{"):
            self.assertIn(mark, page)


        for path in sorted(taskhtml.WEB.glob("*.js")):
            source = path.read_text(encoding="utf-8")
            # serve.js talks to the board server it came from; it is never in a page written to disk
            banned_here = [word for word in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "fetch(", "XMLHttpRequest", "import(") if not (path.name == "serve.js" and word == "fetch(")]
            for banned in banned_here:
                text = source.split("\n", 3)[-1] if path.name == "common.js" else source
                if banned == "fetch(":  # 1.9.x: the browser's fetch, not a method of that name (`READY.fetch(...)` reads the ready answer through serve.js)
                    self.assertIsNone(re.search(r"(?<![\w.])fetch\(", text), f"{path.name}: {banned}")
                    continue
                self.assertNotIn(banned, text, f"{path.name}: {banned}")

    def test_a_board_on_disk_never_carries_the_server_script(self) -> None:
        self.assertNotIn("fetch(", taskhtml.board_page([], "2026-01-01T00:00:00+00:00"))
        self.assertIn("fetch(", taskhtml.board_page([], "2026-01-01T00:00:00+00:00", serve={"actions": ["pause"], "refresh": 10}))

    def test_a_skeleton_without_a_mark_is_an_error_not_a_broken_page(self) -> None:
        with mock.patch.object(taskhtml, "read", lambda name: "<html></html>" if name.endswith(".html") else ""):
            with self.assertRaises(ValueError):
                taskhtml.board_page([], "2026-01-01T00:00:00+00:00")

    def test_a_mark_inside_the_data_is_left_alone(self) -> None:
        text = taskhtml.board_page([], "/*JS*/ /*CSS*/")
        self.assertEqual(page_data(text)["as_of"], "/*JS*/ /*CSS*/")
        self.assertIn('"use strict"', text)

    def test_the_board_lists_every_task_and_links_its_page(self) -> None:
        self.new("alpha")
        self.new("beta", "dev", session=S2)
        (self.root / BASE / "hand").mkdir()
        self.stop(S1)
        self.cli_json("task", "close", "--task", "beta")
        result = self.cli_json("task", "board")
        self.assertEqual(result, {"board": ".workspace/reports/board.html", "tasks": 3, "open": 1, "waiting": 1})  # the closed task is on the board too
        text = (self.root / result["board"]).read_text(encoding="utf-8")
        rows = {item["name"]: item for item in page_data(text)["rows"]}
        self.assertEqual((rows["alpha"]["report"], rows["alpha"]["waiting"], rows["hand"]["status"], rows["hand"]["report"]), ("tasks/alpha/report.html", "等你", "new", ""))
        self.assertTrue((self.root / ".workspace/reports" / rows["alpha"]["report"]).is_file())
        self.assertEqual((rows["beta"]["status"], rows["beta"]["report"]), ("closed", "tasks/beta/report.html"))
        self.assertIsInstance(rows["alpha"]["brief"]["active_s"], float)
        self.assertNotIn("http-equiv", text)
        self.assertEqual(page_data(text)["refresh"], 0)
        self.assertEqual(page_data(text)["hidden"], 0)

    def test_only_the_newest_closed_tasks_are_listed_and_the_page_says_how_many_are_left_out(self) -> None:
        for number, session in enumerate(("c1", "c2", "c3")):
            self.prompt(session)
            self.new(f"old{number}", "qa", session=session)
            self.cli_json("task", "close", "--task", f"old{number}")
        (self.root / ".harness/policies/task.override.json").write_text(json.dumps({"board": {"closed_shown": 2}}), encoding="utf-8")
        result, _problems = taskboard.board_rows(self.root, True)
        self.assertEqual((len([row for row in result["tasks"] if row["status"] == "closed"]), result["closed_hidden"]), (2, 1))
        again, _problems = taskboard.board_rows(self.root, True)  # a closed task's numbers are kept, not worked out again
        self.assertEqual([row["brief"] for row in again["tasks"]], [row["brief"] for row in result["tasks"]])

    def test_a_task_closed_a_moment_ago_gets_its_credits_when_copilot_writes_them(self) -> None:
        """1.7.38 (C11 T2-08): the agent closed the task inside its last turn; Copilot writes the credits when the turn ends. The board must not keep the empty numbers of the first look."""
        self.prompt("c1")
        self.new("fresh", "qa", session="c1")
        self.cli_json("task", "close", "--task", "fresh")
        real = taskboard.insight

        def credits(value):
            def run(root, task, use_events=None):
                info, now = real(root, task, use_events)
                return dict(info, source="copilot-events", totals=dict(info["totals"], aiu=value)), now
            return run

        def aiu() -> Any:
            result, _problems = taskboard.board_rows(self.root, True)
            return next(row for row in result["tasks"] if row["name"] == "fresh")["brief"]["aiu"]

        with mock.patch.object(taskboard, "insight", credits(None)):
            self.assertIsNone(aiu())
        with mock.patch.object(taskboard, "insight", credits(7.5)):
            self.assertEqual(aiu(), 7.5, "worked out again, not the kept empty numbers")
        with mock.patch.object(taskboard, "insight", credits(None)):
            self.assertEqual(aiu(), 7.5, "with credits, it is kept")

    def test_a_task_closed_long_ago_with_no_credits_is_not_worked_out_at_every_look(self) -> None:
        self.prompt("c1")
        self.new("ancient", "qa", session="c1")
        self.cli_json("task", "close", "--task", "ancient")
        path = self.root / BASE / "ancient" / ".task" / "task.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["updated_at"] = "2026-01-01T00:00:00+00:00"
        path.write_text(json.dumps(data), encoding="utf-8")
        real = taskboard.insight
        calls = []

        def run(root, task, use_events=None):
            calls.append(task)
            info, now = real(root, task, use_events)
            return dict(info, source="copilot-events", totals=dict(info["totals"], aiu=None)), now

        with mock.patch.object(taskboard, "insight", run):
            taskboard.board_rows(self.root, True)
            taskboard.board_rows(self.root, True)
        self.assertEqual(len([call for call in calls if call.endswith("ancient")]), 1)

    def test_a_served_board_writes_a_tasks_page_only_when_it_is_missing(self) -> None:
        """1.6.109: the served board asks for the rows every few seconds and draws a task's page when it is asked for; writing every page each time only cost time."""
        self.new("alpha")
        page = common.task_report_file(self.root, "alpha", common.REPORT_HTML)
        with mock.patch.object(taskboard, "write_task_page", wraps=taskboard.write_task_page) as wrote:
            taskboard.board_rows(self.root, True, rewrite=False)
            result, _problems = taskboard.board_rows(self.root, True, rewrite=False)
            self.assertEqual(wrote.call_count, 1)
            self.assertEqual(result["tasks"][0]["report"], page.relative_to(self.root / common.REPORTS_DIR).as_posix())
            data = self.data("alpha")
            data["updated_at"] = "2099-01-01T00:00:00+00:00"  # the task changed
            (self.root / BASE / "alpha" / ".task" / "task.json").write_text(json.dumps(data), encoding="utf-8")
            taskboard.board_rows(self.root, True, rewrite=False)
            self.assertEqual(wrote.call_count, 1)  # 1.8.x: a task that changes at every hook does not get its page written again
            page.unlink()  # the task page links to the file: one that is gone is written again
            taskboard.board_rows(self.root, True, rewrite=False)
            self.assertEqual(wrote.call_count, 2)
            taskboard.board_rows(self.root, True)  # a board on disk writes every page each time
            self.assertEqual(wrote.call_count, 3)
            page.write_text("old", encoding="utf-8")
            self.cli_json("task", "report", "--task", "alpha")  # `task report` writes a current one when it is asked
            self.assertNotEqual(page.read_text(encoding="utf-8"), "old")

    def test_refresh_writes_the_board_again_over_the_same_files_until_it_is_stopped(self) -> None:
        self.new("alpha")
        reports = self.root / ".workspace/reports"
        seen: List[Any] = []

        def sleep(seconds: float) -> None:  # between two boards: a second task appears
            seen.append((seconds, len(page_data((reports / "board.html").read_text(encoding="utf-8"))["rows"])))
            if len(seen) == 1:
                self.new("beta", "dev", session=S2)

        printed = io.StringIO()
        opened: List[str] = []
        with mock.patch.object(taskboard.time, "sleep", sleep):
            result = taskboard.keep_fresh(self.root, False, 30, lambda board: opened.append(board) or True, printed, rounds=3)
        self.assertEqual(seen, [(30, 1), (30, 2)])  # the page of the second round has the new task
        self.assertEqual((result["written"], result["tasks"], opened), (3, 2, [".workspace/reports/board.html"]))  # the browser is opened once
        self.assertEqual(printed.getvalue().count("\n"), 1)
        self.assertIn("每 30 秒重新生成", printed.getvalue())
        text = (reports / "board.html").read_text(encoding="utf-8")
        self.assertIn('http-equiv="refresh" content="30"', text)
        self.assertEqual(page_data(text)["refresh"], 30)
        self.assertIn('http-equiv="refresh" content="30"', (reports / "tasks/alpha/report.html").read_text(encoding="utf-8"))
        files = sorted(path.relative_to(reports).as_posix() for path in reports.rglob("*") if path.is_file() and path.name != ".gitkeep")
        self.assertEqual(files, ["board.html", "tasks/alpha/report.html", "tasks/beta/report.html"])  # three rounds, still one file each

    def test_ctrl_c_ends_refresh_without_an_error(self) -> None:
        self.new("alpha")

        def sleep(_seconds: float) -> None:
            raise KeyboardInterrupt

        with mock.patch.object(taskboard.time, "sleep", sleep):
            self.assertEqual(taskboard.keep_fresh(self.root, False, 5, out=io.StringIO()), {"_text": ""})

    def test_a_page_another_program_is_reading_is_tried_again_and_does_not_end_refresh(self) -> None:
        path = self.root / ".workspace/reports/board.html"
        common.replace_text(path, "one")
        real, refused = os.replace, [3]

        def replace(source: Any, target: Any) -> None:  # what Windows does while a browser loads the page
            if refused[0]:
                refused[0] -= 1
                raise PermissionError(13, "Permission denied")
            real(source, target)

        with mock.patch.object(common.os, "replace", replace), mock.patch.object(common.time, "sleep", lambda _s: None):
            common.replace_text(path, "two")
            self.assertEqual(path.read_text(encoding="utf-8"), "two")
            refused[0] = 99
            with self.assertRaises(PermissionError):
                common.replace_text(path, "three")
        self.assertEqual((path.read_text(encoding="utf-8"), [item.name for item in path.parent.glob("*.tmp")]), ("two", []))  # the page of before stays, nothing is left behind

        self.new("alpha")
        real_board, calls = taskboard.board, []

        def board(*args: Any) -> Dict[str, Any]:
            calls.append(1)
            if len(calls) == 2:
                raise PermissionError(13, "Permission denied")
            return real_board(*args)

        with mock.patch.object(taskboard, "board", board), mock.patch.object(taskboard.time, "sleep", lambda _s: None):
            result = taskboard.keep_fresh(self.root, False, 5, out=io.StringIO(), rounds=3)
        self.assertEqual((len(calls), result["written"], result["tasks"]), (3, 3, 1))

    def test_the_task_page_says_what_the_task_waits_for_at_this_moment(self) -> None:
        self.new()
        page = self.root / ".workspace/reports/tasks/job/report.html"
        self.cli_json("task", "report")
        self.assertIsNone(page_data(page.read_text(encoding="utf-8"))["now"])  # the agent has not stopped: it waits for nothing
        self.stop(S1)
        self.cli_json("task", "board")
        now = page_data(page.read_text(encoding="utf-8"))["now"]
        self.assertEqual((now["text"], isinstance(now["seconds"], int)), ("等你", True))
        with mock.patch.object(tasklife, "seconds_since", lambda _stamp: 600.0):  # ten minutes later nothing happened: the line grows, and "waiting for you" with it
            taskboard.board(self.root)
            data = page_data(page.read_text(encoding="utf-8"))
            listed = taskboard.board(self.root)
        info = data["info"]
        self.assertEqual((data["now"]["seconds"], data["now"]["why"], info["totals"]["waiting_s"]), (600, "stopped", 600.0))
        self.assertEqual([(item["seconds"], item["reason"], item.get("open")) for item in info["waits"]], [(600.0, "reply", True)])
        self.assertEqual(info["findings"][0]["kind"], "waiting")  # the sentences are written again with the wait in
        self.assertEqual(listed["tasks"], 1)
        self.cli_json("task", "close")
        closed = page_data(page.read_text(encoding="utf-8"))
        self.assertIsNone(closed["now"])  # a closed task waits for nothing
        self.assertEqual((closed["info"]["totals"]["waiting_s"], closed["info"]["waits"]), (0.0, []))
        self.assertIn('"report.gap.open"', (taskhtml.WEB / "task.js").read_text(encoding="utf-8"))
        script = (taskhtml.WEB / "task.js").read_text(encoding="utf-8")
        self.assertIn('t("report.now"', script)
        self.assertIn("as_of: full(info.as_of", script)

    def test_the_board_keeps_itself_fresh_for_a_person_and_returns_for_anything_else(self) -> None:
        seconds = taskboard.refresh_seconds
        self.assertEqual(seconds(None, False, True), taskboard.DEFAULT_REFRESH)  # a person at a terminal, nothing asked
        self.assertEqual(seconds(None, False, False), 0)  # an agent, a script, a pipe: a command that never returns would hang it
        self.assertEqual((seconds(None, True, True), seconds(0, False, True), seconds(30, True, True)), (0, 0, 0))  # --once, --refresh 0
        self.assertEqual((seconds(30, False, True), seconds(30, False, False), seconds(-5, False, True)), (30, 30, 0))  # asked outright
        self.new()
        self.assertEqual(self.cli_json("task", "board")["tasks"], 1)  # the tests are no terminal: it returned
        self.assertEqual(self.cli_json("task", "board", "--once")["tasks"], 1)

    def test_a_long_reason_wraps_inside_its_cell(self) -> None:
        css = (taskhtml.WEB / "page.css").read_text(encoding="utf-8")
        self.assertRegex(css, r"\.tag\.long\{[^}]*white-space:normal[^}]*overflow-wrap:anywhere")
        self.assertIn('node.title = [held ? t("board.win.rail.s.held") : "", waitText(row), waitTip(row)].filter(Boolean).join("\\n")', (taskhtml.WEB / "common.js").read_text(encoding="utf-8"))  # 1.9.2 (U8): the tag is the state's one word; the long reason is its hover

    def test_the_buttons_of_a_row_scroll_sideways_and_only_what_it_waits_for_is_marked(self) -> None:
        css = (taskhtml.WEB / "page.css").read_text(encoding="utf-8")
        self.assertRegex(css, r"\.act-strip\{[^}]*flex-wrap:nowrap[^}]*overflow-x:auto")
        self.assertIn('h("span", {class: "slot"}, got.main)', (taskhtml.WEB / "board.js").read_text(encoding="utf-8"))  # (front-end rework) one main button per row, the rest behind ⋯
        self.assertIn('!CONTROLS.includes(item.action)', (taskhtml.WEB / "common.js").read_text(encoding="utf-8"))

    def test_a_click_asks_the_server_again_in_place_and_does_not_reload_the_board(self) -> None:
        """A reload draws the board from nothing, so no robot slides or springs after the very click that changed something."""
        serve = (taskhtml.WEB / "serve.js").read_text(encoding="utf-8")
        self.assertEqual(serve.count("location.reload()"), 3, "the fallback of a page that has no board in it (the task page), a language that changed, and a pairing link pasted into an open tab")
        self.assertIn("data.language !== document.documentElement.lang && !reloading", serve)
        self.assertIn("const done = () => (after ? after() : location.reload());", serve)
        self.assertIn("SERVE.onChange(refresh)", (taskhtml.WEB / "board.js").read_text(encoding="utf-8"))

    def test_an_empty_board(self) -> None:
        data = page_data(taskhtml.board_page([], "2026-01-01T00:00:00+00:00"))
        self.assertEqual((data["rows"], data["text"]["board.empty"]), ([], "暂无任务。"))

    def test_one_broken_task_does_not_take_the_board_away(self) -> None:
        self.new("good")
        self.new("bad", session=S2)
        original = taskinsight.of_task

        def of_task(root: Path, task: str, use_events: Any = None) -> Dict[str, Any]:
            if task.endswith("bad"):
                raise ValueError("broken")
            return original(root, task, use_events)

        with mock.patch.object(taskinsight, "of_task", of_task):
            result = taskboard.board(self.root)
        self.assertEqual([item["task"] for item in result["problems"]], [f"{BASE}/bad"])
        rows = {item["name"]: item for item in page_data((self.root / result["board"]).read_text(encoding="utf-8"))["rows"]}
        self.assertEqual((rows["good"]["report"], rows["bad"]["report"], rows["bad"]["brief"]), ("tasks/good/report.html", "", None))


class RoundsTests(TaskCase):
    """A task written back and opened again (round 2): the report and the board row come in a whole and in one piece per round."""

    def setUp(self) -> None:
        super().setUp()
        patcher = mock.patch.dict(os.environ, {"COPILOT_HOME": self.env["COPILOT_HOME"]})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.new()
        self.promoted()  # round 1, in the prompt of the session's start
        self.prompt("again")
        self.open()  # round 2
        log = self.root / ".harness" / "runtime" / "logs" / "vscode" / f"{SESSION}.jsonl"
        rows = self.log_lines(f"vscode/{SESSION}.jsonl")
        self.first = datetime.fromisoformat(rows[0]["at"])
        self.second = self.first + timedelta(seconds=300)
        later = [item for item in rows if item["event"] == "UserPromptSubmit"][1]
        later["at"] = self.second.isoformat()
        log.write_text("\n".join(json.dumps(item) for item in rows) + "\n", encoding="utf-8")
        path = self.root / TASK / ".task" / "task.json"
        data = self.data()
        opened = (self.second + timedelta(seconds=5)).isoformat()
        data["round_started_at"] = opened
        data["sessions"][-1]["at"] = opened
        for event in data["events"]:
            if event["what"] == "new-round":
                event["at"] = opened
        path.write_text(json.dumps(data), encoding="utf-8")
        folder = Path(self.env["COPILOT_HOME"]) / "session-state" / SESSION
        folder.mkdir(parents=True, exist_ok=True)
        records = one_prompt(self.first, 10, 1, 40000) + one_prompt(self.second, 30, 2, 70000)
        (folder / "events.jsonl").write_text("\n".join(json.dumps(item) for item in records) + "\n", encoding="utf-8")

    def test_each_round_counts_its_own_prompts_and_all_is_the_sum(self) -> None:
        info = taskinsight.of_task(self.root, TASK)
        self.assertEqual((info["current_round"], sorted(info["by_round"])), (2, ["1", "2"]))
        one, two = info["by_round"]["1"], info["by_round"]["2"]
        self.assertEqual((one["totals"]["prompts"], two["totals"]["prompts"], info["totals"]["prompts"]), (1, 1, 2))
        self.assertEqual((one["totals"]["aiu"], two["totals"]["aiu"], info["totals"]["aiu"]), (10.0, 20.0, 30.0))  # the usage counter runs on: 30 - 10
        for key in ("active_s", "tool_calls", "failed_tool_calls", "aiu", "premium_requests"):
            self.assertEqual(round(one["totals"][key] + two["totals"][key], 2), round(info["totals"][key], 2), key)
        self.assertEqual([entry["n"] for entry in two["prompts"]], [2])
        self.assertEqual((one["span"]["from"][:19], two["span"]["from"][:19]), (self.first.isoformat()[:19], self.second.isoformat()[:19]))
        self.assertEqual(one["totals"]["waiting_s"], round(info["waits"][0]["seconds"] + one["totals"]["approval_s"], 3))  # the long wait before the person came back is round 1's, with its approval (W9-03)
        self.assertEqual(two["totals"]["waiting_s"], two["totals"]["approval_s"])

    def test_the_agent_gets_all_rounds_and_no_round_tables(self) -> None:
        found = taskinsight.for_agent(taskinsight.of_task(self.root, TASK), True)
        self.assertNotIn("by_round", found)
        self.assertEqual(found["totals"]["prompts"], 2)

    def test_a_task_of_one_round_has_no_round_data(self) -> None:
        info = taskinsight.build(self.root, TASK, {**self.data(), "round": 1, "rounds": []}, True)
        self.assertNotIn("by_round", info)
        self.assertNotIn("current", taskinsight.brief(info))

    def test_the_board_row_has_the_numbers_of_the_current_round_too(self) -> None:
        rows = {item["name"]: item for item in taskboard.board_rows(self.root, True)[0]["tasks"]}
        brief = rows[NAME]["brief"]
        self.assertEqual((brief["prompts"], brief["aiu"], brief["current"]["prompts"], brief["current"]["aiu"]), (2, 30.0, 1, 20.0))
        self.assertNotIn("current", brief["current"])

    def test_the_row_says_where_the_time_went_from_the_sum_of_the_prompts(self) -> None:
        rows = {item["name"]: item for item in taskboard.board_rows(self.root, True)[0]["tasks"]}
        spent = rows[NAME]["brief"]["time"]
        self.assertEqual((round(spent["model_s"]), round(spent["tool_s"]), round(spent["approval_s"]), round(spent["subagent_s"]), spent["known"]), (56, 30, 10, 24, True))  # two prompts of one_prompt
        totals = taskinsight.of_task(self.root, TASK)["totals"]
        self.assertEqual(spent["waiting_s"], round(totals["waiting_s"] - totals["approval_s"], 3))  # between prompts: the approvals are a part of their own beside it (W9-03)
        self.assertIn("time", rows[NAME]["brief"]["current"])

    def test_the_time_is_not_known_without_copilots_record(self) -> None:
        for source, model in (("hook-log", None), ("none", None), ("hook-log", 5.0), ("copilot-events", None)):
            totals = {"prompts": 1, "active_s": 9.0, "waiting_s": 3.0, "aiu": None, "premium_requests": None, "reviews": 0, "review_fails": 0, "model_s": model, "tool_s": 1.0, "approval_s": 0.0, "subagent_s": 0.0}
            spent = taskinsight.brief({"totals": totals, "source": source})["time"]
            self.assertEqual(spent, {"model_s": None, "tool_s": None, "subagent_s": None, "approval_s": None, "waiting_s": None, "known": False})

    def test_the_page_carries_all_rounds_and_each_round(self) -> None:
        info, now = taskboard.insight(self.root, TASK)
        data = page_data(taskhtml.task_page(info, 0, now))["info"]
        self.assertEqual(sorted(data["by_round"]), ["1", "2"])
        self.assertEqual(data["by_round"]["1"]["totals"]["prompts"], 1)
        self.assertEqual(data["totals"]["prompts"], 2)


if __name__ == "__main__":
    unittest.main()


class CheckDotsTests(BoardCase):
    """B70: what the board draws for the independent checks of a row (`taskreview.dots`), and the page's three classes of actions."""

    @staticmethod
    def data(n: int, verdicts: List[str], pending: bool = False, waived: bool = False) -> Dict[str, Any]:
        from modules.task import taskreview  # noqa: F401 - the module under test

        rounds = [{"task_round": 1, "number": number, "verdict": verdict, "digest": "d"} for number, verdict in enumerate(verdicts, 1)]
        if pending:
            rounds.append({"task_round": 1, "number": len(rounds) + 1, "verdict": ""})
        return {"round": 1, "review": {"n": n, "rounds": rounds, "extra": 0, "waived": {"task_round": 1} if waived else None}}

    def test_each_state_of_the_dots(self) -> None:
        from modules.task import taskreview

        self.assertEqual(taskreview.dots(self.data(0, []))["n"], 0)
        passed = taskreview.dots(self.data(3, ["PASS", "PASS"]))
        self.assertEqual((passed["n"], passed["passes"], passed["total"], passed["fails"], passed["last"], passed["pending"]), (3, 2, 2, 0, "PASS", False))
        failed = taskreview.dots(self.data(2, ["PASS", "FAIL"]))
        self.assertEqual((failed["passes"], failed["fails"], failed["last"]), (0, 1, "FAIL"))
        self.assertTrue(taskreview.dots(self.data(2, ["PASS"], pending=True))["pending"])
        self.assertTrue(taskreview.dots(self.data(2, [], waived=True))["waived"])

    def test_a_listed_row_has_checks_and_no_agent_can_break_the_list(self) -> None:
        self.assertEqual(tasklife.checks_of({"round": 1}).get("n"), 0)
        self.assertEqual(tasklife.checks_of({"review": "broken", "round": 1}), {})

    def test_the_board_page_has_the_list_structure(self) -> None:
        board = (Path(__file__).resolve().parents[1] / "engine" / "modules" / "task" / "web" / "board.js").read_text(encoding="utf-8")
        for text in ("Lobby.robot(", "rightMarks(", "act-menu", "Status.stages(", "br.copyname"):  # (front-end rework) the robot is the face of a row (its kind in the card), the checks are a mark of the details line
            self.assertIn(text, board)
        for gone in ('header("kind")', 'header("updated")', 't("task.tier.'):
            self.assertNotIn(gone, board)
        for language in ("en", "zh"):
            table = messages.table(language)
            for key in ("board.col.credits", "board.checks.tip", "board.menu.more"):
                self.assertIn(key, table)
            self.assertNotIn("AIU", " ".join(text for name, text in table.items() if name.startswith(("board.", "report."))))
