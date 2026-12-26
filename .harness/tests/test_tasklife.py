"""A task's life (B24, M11-1, M11-2): new, open, upgrade, close and open again, list. And the message table (M11-11)."""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict
from unittest import mock

from support import ENGINE, HarnessTestCase, confirm_requirement, payload, subagent_start

from core import messages, tasks
from core.paths import utc_now
from core.state import update_state
from modules.task import task as task_ops
from modules.task import tasklife
from modules.task.common import CommandError

S1, S2 = "session-one", "session-two"
BASE = tasks.TASKS_DIR


class LifeCase(HarnessTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.base = str(self.root.resolve())
        for session in (S1, S2):
            self.hook(payload("UserPromptSubmit", session, prompt="hello"))

    def new(self, name: str = "job", kind: str = "rca", *extra: str, session: str = S1) -> Dict[str, Any]:
        return self.cli_json("task", "new", name, "--kind", kind, "--session-id", session, *extra)

    def open(self, name: str = "job", session: str = S1) -> Dict[str, Any]:
        return self.cli_json("task", "open", name, "--session-id", session)

    def refused(self, *arguments: str) -> str:
        completed = self.cli(*arguments)
        self.assertEqual(completed.returncode, 1, completed.stdout)
        return completed.stderr

    def folder(self, name: str = "job") -> Path:
        return self.root / BASE / name

    def data(self, name: str = "job") -> Dict[str, Any]:
        return json.loads((self.folder(name) / ".task" / "task.json").read_text(encoding="utf-8"))

    def names(self, name: str = "job") -> set:
        return {path.name for path in self.folder(name).iterdir()}

    def active(self, session: str = S1) -> Any:
        return self.session_state(session).get("active_task")

    def write(self, relative: str, session: str = S1) -> Dict[str, Any]:
        data = payload("PreToolUse", session, tool_name="Write", tool_input={"path": f"{self.base}/{relative}", "file_text": "x"})
        data["cwd"] = self.base
        return self.hook(data)

    def listed(self, *extra: str) -> Dict[str, Any]:
        return self.cli_json("task", "list", *extra)


class NewTests(LifeCase):
    def test_each_tier_gets_its_files_and_no_more(self) -> None:
        expected = {
            "light": {"TASK.md", ".task"},
            "medium": {"TASK.md", "REQ.md", "REQ", "REF", "LOG.md", ".task"},
            "full": {"TASK.md", "REQ.md", "REQ", "REF", "LOG.md", "TODO.md", "DEV", "TEST", "TEST.md", ".task"},  # TEST.md: a dev or fix task only
        }
        for tier, names in expected.items():
            with self.subTest(tier):
                result = self.new(f"t-{tier}", "dev", "--tier", tier)
                self.assertEqual(self.names(f"t-{tier}"), names)
                self.assertEqual(result["tier"], tier)
                self.assertNotIn("PLAN.md", names)  # an empty plan would read as a plan that waits for approval

    def test_the_tier_follows_the_kind_when_it_is_left_out(self) -> None:
        for kind, tier in tasks.DEFAULT_TIER.items():
            with self.subTest(kind):
                self.assertEqual(self.new(f"k-{kind}", kind)["tier"], tier)
        self.assertEqual(set(tasks.DEFAULT_TIER), set(tasks.KINDS))

    def test_the_state_holds_what_the_list_needs(self) -> None:
        self.new()
        data = self.data()
        self.assertEqual((data["kind"], data["tier"], data["status"], data["session_id"]), ("rca", "medium", "open", S1))
        self.assertIsNone(data["waiting"])
        self.assertTrue(data["updated_at"])

    def test_the_task_file_names_the_kind_and_tier_in_words(self) -> None:
        self.new("cha-dingdan")
        text = (self.folder("cha-dingdan") / "TASK.md").read_text(encoding="utf-8")
        self.assertIn("# TASK：cha-dingdan", text)
        self.assertIn("**种类**：RCA", text)
        self.assertIn("**档位**：中", text)
        self.assertNotIn("{", text.split("## 要读的文件")[0])

    def test_the_session_picks_the_task_up(self) -> None:
        result = self.new()
        self.assertEqual(result["task"], f"{BASE}/job")
        self.assertEqual(self.active(), f"{BASE}/job")
        self.assertEqual(result["read_first"], f"{BASE}/job/TASK.md")

    def test_an_existing_name_is_refused(self) -> None:
        self.new()
        self.assertIn("已经有了", self.refused("task", "new", "job", "--kind", "qa", "--session-id", S1))
        (self.root / BASE / "hand").mkdir()  # a folder the person made
        self.assertIn("已经有了", self.refused("task", "new", "hand", "--kind", "qa", "--session-id", S1))

    def test_a_bad_name_is_refused(self) -> None:
        for name in ("a/b", "a\\b", ".hidden", "x" * 81, " "):
            with self.subTest(name):
                self.assertIn("任务名", self.refused("task", "new", name, "--kind", "qa", "--session-id", S1))
        self.assertFalse((self.root / BASE).exists())

    def test_a_task_name_is_lowercase_letters_digits_and_single_hyphens_and_the_refusal_says_the_name_to_use(self) -> None:
        """1.9.2 (U3): the name is the folder and the name in every command; the same rule as the New task form, which fixes what it can while typing."""
        for good in ("job", "orders-dup-ids", "a1b", "x" * 48, "q3-revenue-2"):
            with self.subTest(good):
                self.assertEqual(tasklife.clean_name(good), good)
        for bad in ("Job", "a_b", "a.b", "a b", "a--b", "-ab", "ab-", "1ab", "查订单", "a/b", "a<b", "a;b", "$HOME"):
            with self.subTest(bad), self.assertRaises(CommandError) as caught:
                tasklife.clean_name(bad)
            self.assertIn("小写字母、数字和 `-`", str(caught.exception))
        self.assertIn("`orders-dup-ids`", self.refused("task", "new", "Orders_Dup.ids", "--kind", "qa", "--session-id", S1))
        self.assertEqual(tasklife.fixed_name("  Orders_Dup..ids- "), "orders-dup-ids")
        for short in ("a", "ab", "x" * 49):
            with self.subTest(short), self.assertRaises(CommandError) as caught:
                tasklife.clean_name(short)
            self.assertIn("3 到 48", str(caught.exception))
        for name in ("con", "prn", "aux", "nul", "com1", "com9", "lpt1", "lpt9"):  # the names Windows keeps for devices
            with self.subTest(name), self.assertRaises(CommandError) as caught:
                tasklife.clean_name(name)
            self.assertIn("Windows", str(caught.exception))
        self.assertEqual(tasklife.clean_name("com10"), "com10")

    def test_a_name_that_differs_only_by_case_from_an_old_task_is_taken(self) -> None:
        (self.root / BASE / "Old-Task").mkdir(parents=True)  # a task made before the rule keeps its capitals
        self.assertIn("已经有了", self.refused("task", "new", "old-task", "--kind", "qa", "--session-id", S1))

    def test_a_refused_new_leaves_no_folder(self) -> None:
        self.assertIn("没有会话", self.refused("task", "new", "job", "--kind", "qa", "--session-id", "nobody"))
        update_state(self.root, "vscode", S2, lambda state: state.update(parent_session_id=S1))
        self.assertIn("子 agent", self.refused("task", "new", "job", "--kind", "qa", "--session-id", S2))
        self.assertFalse(self.folder().exists())

    def test_an_admin_session_is_refused(self) -> None:
        update_state(self.root, "vscode", S1, lambda state: state.update(admin={"on": True}))
        self.assertIn("admin", self.refused("task", "new", "job", "--kind", "qa", "--session-id", S1))

    def test_a_missing_template_does_not_stop_it(self) -> None:
        made = tasklife.add_files(self.root, f"{BASE}/bare", "light", "qa")
        self.assertEqual(made, ["TASK.md"])
        self.assertTrue((self.folder("bare") / "TASK.md").read_text(encoding="utf-8").strip())


class OpenTests(LifeCase):
    def test_another_session_picks_the_task_up(self) -> None:
        self.new()
        result = self.open(session=S2)
        self.assertTrue(result["resumed"])
        self.assertFalse(result["reopened"])
        self.assertEqual(self.active(S2), f"{BASE}/job")
        self.assertEqual(self.data()["session_id"], S2)

    def test_a_closed_task_is_opened_again_and_its_folder_never_moved(self) -> None:
        self.new()
        before = sorted(str(path.relative_to(self.root)) for path in self.folder().rglob("*") if ".task" not in path.parts)
        self.cli_json("task", "close", "--task", "job")
        self.assertEqual(self.data()["status"], "closed")
        self.assertTrue(self.folder().is_dir())
        self.assertIsNone(self.active())
        result = self.open()
        self.assertTrue(result["reopened"])
        self.assertEqual(self.data()["status"], "open")
        self.assertEqual(sorted(str(path.relative_to(self.root)) for path in self.folder().rglob("*") if ".task" not in path.parts), before)

    def test_reopening_a_closed_task_that_is_not_written_back_points_to_fork(self) -> None:
        self.new(kind="rca")
        self.cli_json("task", "close", "--task", "job")
        text = self.open()["next"]
        self.assertIn("task fork <", text)
        self.assertIn("--from job", text)
        self.assertEqual(self.data()["status"], "open")

    def test_reopening_a_closed_dev_task_has_no_fork_hint(self) -> None:
        self.new(kind="dev")
        self.cli_json("task", "close", "--task", "job")
        self.assertNotIn("task fork", self.open()["next"])

    def test_a_folder_the_person_made_can_be_opened(self) -> None:
        (self.root / BASE / "hand" / "REQ").mkdir(parents=True)
        result = self.open("hand")
        self.assertEqual(result["task"], f"{BASE}/hand")
        self.assertEqual((result["kind"], result["tier"]), ("", ""))

    def test_a_task_that_does_not_exist_is_refused_with_what_to_do(self) -> None:
        text = self.refused("task", "open", "nope", "--session-id", S1)
        self.assertIn("没有任务 `nope`", text)
        self.assertIn("task list --all", text)

    def test_a_session_changes_task_and_the_one_it_left_stays_open(self) -> None:
        self.new("first")
        result = self.new("second", "qa")
        self.assertEqual(result["left_open"], f"{BASE}/first")
        self.assertIn("task open first", result["next"])
        self.assertEqual(self.active(), f"{BASE}/second")
        self.assertEqual(self.data("first")["status"], "open")
        self.assertEqual(self.open("first")["left_open"], f"{BASE}/second")


class WriteScopeTests(LifeCase):
    def test_the_gate_follows_the_task_the_session_holds(self) -> None:
        self.new("first", "dev")
        self.new("second", "dev", session=S2)
        self.assertEqual(self.write(f"{BASE}/first/RCA.md"), {})
        self.assertEqual(self.write(f"{BASE}/second/RCA.md")["permissionDecision"], "deny")
        self.assertEqual(self.write(f"{BASE}/second/RCA.md", S2), {})
        self.assertEqual(self.write(f"{BASE}/first/RCA.md", S2)["permissionDecision"], "deny")
        self.open("second")  # the first session changes task: so does what it may write
        self.assertEqual(self.write(f"{BASE}/second/RCA.md"), {})
        self.assertEqual(self.write(f"{BASE}/first/RCA.md")["permissionDecision"], "deny")

    def test_the_rules_of_a_task_hold_in_the_new_place(self) -> None:
        self.new("job", "dev")
        self.assertEqual(self.write("README.md")["permissionDecision"], "deny")
        self.assertIn("PLAN.md", self.write(f"{BASE}/job/DEV/repo/a.sql")["permissionDecisionReason"])
        self.assertEqual(self.write(f"{BASE}/job/REQ/x.md")["permissionDecision"], "deny")
        self.assertIn("CLI", self.write(f"{BASE}/job/.task/task.json")["permissionDecisionReason"])
        for name in ("TASK.md", "REQ.md", "TODO.md", "LOG.md", "DESIGN.md", "TEST/case.md"):
            self.assertEqual(self.write(f"{BASE}/job/{name}"), {}, name)

    def test_the_state_file_is_closed_to_a_session_with_no_task_too(self) -> None:
        self.new("job", session=S2)
        self.assertIn("CLI", self.write(f"{BASE}/job/.task/task.json")["permissionDecisionReason"])

    def test_a_closed_task_binds_nobody(self) -> None:
        self.new()
        self.cli_json("task", "close", "--task", "job")
        self.assertEqual(self.write("notes.txt"), {})

    def test_a_subagent_of_the_session_writes_inside_the_same_task(self) -> None:
        self.new()
        self.hook(subagent_start(S1, "reviewer"))
        self.hook(payload("UserPromptSubmit", "child", prompt="check it"))
        self.assertEqual(self.write(f"{BASE}/job/REVIEW.md", "child"), {})
        self.assertEqual(self.write("README.md", "child")["permissionDecision"], "deny")


class UpgradeTests(LifeCase):
    def test_qa_to_dev_adds_what_is_missing_and_touches_nothing_else(self) -> None:
        self.new("job", "qa")
        task_file = self.folder() / "TASK.md"
        task_file.write_text("mine\n", encoding="utf-8")
        (self.folder() / "LOG.md").write_text("my log\n", encoding="utf-8")
        result = self.cli_json("task", "upgrade", "--tier", "full")
        self.assertEqual(result["from"], "light")
        self.assertEqual(result["made"], ["REQ.md", "REQ/", "REF/", "TODO.md", "DEV/", "TEST/"])
        self.assertEqual(task_file.read_text(encoding="utf-8"), "mine\n")
        self.assertEqual((self.folder() / "LOG.md").read_text(encoding="utf-8"), "my log\n")
        self.assertEqual(self.data()["tier"], "full")
        self.assertIn("TASK.md", result["next"])
        self.assertIn("upgrade", [item["what"] for item in self.data()["events"]])

    def test_one_step_up(self) -> None:
        self.new("job", "qa")
        self.assertEqual(self.cli_json("task", "upgrade", "--tier", "medium")["made"], ["REQ.md", "REQ/", "REF/", "LOG.md"])

    def test_down_and_same_are_refused(self) -> None:
        self.new("job", "dev")
        self.assertIn("只能升", self.refused("task", "upgrade", "--tier", "light"))
        self.assertIn("已经是", self.refused("task", "upgrade", "--tier", "full"))

    def test_a_q_and_a_task_becomes_other_work(self) -> None:
        self.new("job", "qa")
        result = self.cli_json("task", "upgrade", "--kind", "dev")
        self.assertEqual((result["kind"], result["tier"], result["from"]), ("dev", "full", "light"))
        self.assertEqual((self.data()["kind"], self.data()["tier"]), ("dev", "full"))
        self.assertIn("DEV/", result["made"])
        self.assertIn("TASK.md", result["next"])
        self.assertEqual([(item["what"], item["detail"]) for item in self.data()["events"][-2:]], [("kind", "qa -> dev"), ("upgrade", "light -> full")])

    def test_a_full_q_and_a_task_keeps_its_tier_when_it_becomes_other_work(self) -> None:
        self.new("job", "qa")
        self.assertIn("--kind", self.cli_json("task", "upgrade", "--tier", "full")["next"])  # more files do not change what the page calls it
        self.assertEqual(self.data()["kind"], "qa")
        result = self.cli_json("task", "upgrade", "--kind", "rca")
        self.assertEqual((result["kind"], result["tier"], result["made"]), ("rca", "full", []))
        self.assertEqual((self.data()["events"][-1]["what"], self.data()["events"][-1]["detail"]), ("kind", "qa -> rca"))

    def test_only_a_q_and_a_task_changes_its_kind(self) -> None:
        self.new("job", "rca")
        self.assertIn("分出新任务", self.refused("task", "upgrade", "--kind", "dev"))
        self.assertEqual(self.data()["kind"], "rca")

    def test_a_closed_task_is_refused(self) -> None:
        self.new("job", "qa")
        self.cli_json("task", "close", "--task", "job")
        self.assertIn("已经关闭", self.refused("task", "upgrade", "--task", "job", "--tier", "full"))

    def test_a_task_with_no_tier_can_be_given_one(self) -> None:
        (self.root / BASE / "hand").mkdir(parents=True)
        self.open("hand")
        self.assertEqual(self.cli_json("task", "upgrade", "--tier", "medium")["made"], ["TASK.md", "REQ.md", "REQ/", "REF/", "LOG.md"])


class ListTests(LifeCase):
    def test_a_damaged_task_file_is_listed_as_broken_not_as_not_started(self) -> None:
        tasks.state_file(self.root, f"{tasks.TASKS_DIR}/t-bad").parent.mkdir(parents=True)
        tasks.state_file(self.root, f"{tasks.TASKS_DIR}/t-bad").write_text("{ not json", encoding="utf-8")
        tasks.task_dir(self.root, f"{tasks.TASKS_DIR}/t-new").mkdir(parents=True)
        rows = {row["name"]: row for row in tasklife.list_tasks(self.root, everything=True)["tasks"]}
        self.assertEqual((rows["t-bad"]["state"], rows["t-bad"]["status"]), ("broken", "new"))
        self.assertEqual(rows["t-new"]["state"], "new")

    def test_every_reader_says_a_damaged_task_file_is_damaged_and_none_takes_it_for_a_fresh_task(self) -> None:
        # W6-22: list and board said "task file damaged"; `task status` and `task report` said "has not started, run task open", and `task open` wrote a fresh task.json over the damaged one
        import doctor

        from modules.task import taskinsight

        self.new("job")
        path = tasks.state_file(self.root, f"{BASE}/job")
        path.write_text(path.read_text(encoding="utf-8")[:40], encoding="utf-8")  # cut short, as the walk did by hand
        damaged = path.read_bytes()
        file = path.relative_to(self.root).as_posix()
        for command in (("task", "status", "--task", "job"), ("task", "report", "--task", "job"), ("task", "open", "job", "--session-id", S1)):
            said = self.refused(*command)
            self.assertIn(file, said, command)
            self.assertNotIn("task open job --session-id", said, command)
        self.assertEqual(path.read_bytes(), damaged, "nothing was written over it")
        with self.assertRaises(CommandError) as caught:
            taskinsight.of_task(self.root, f"{BASE}/job")
        self.assertEqual(str(caught.exception), messages.text("task.damaged", task=f"{BASE}/job", file=file))
        report = doctor.Report()
        doctor.check_task_files(report, self.root)
        self.assertEqual(report.lines, ["[WARN]  " + messages.text("doctor.task.damaged", task=f"{BASE}/job", file=file)])
        self.assertIn("task_files", doctor.RECORD_STEPS)
        page = (ENGINE / "modules" / "task" / "web" / "desk.js").read_text(encoding="utf-8")
        self.assertIn('row.status === "new" ? (info.state === "broken" ? "failed" : "new")', page, "the head says Damaged, not Not started")

    def test_no_tasks(self) -> None:
        self.assertEqual(self.listed(), {"tasks": [], "open": 0, "waiting": 0, "paused": 0, "promote_queue": []})

    def test_open_tasks_are_listed_and_closed_ones_only_with_all(self) -> None:
        self.new("aaa", "qa")
        self.new("bbb", "dev", session=S2)
        self.cli_json("task", "close", "--task", "aaa")
        rows = self.listed()["tasks"]
        self.assertEqual([(row["name"], row["kind"], row["tier"], row["status"]) for row in rows], [("bbb", "dev", "full", "open")])
        everything = self.listed("--all")
        self.assertEqual([row["name"] for row in everything["tasks"]], ["bbb", "aaa"])
        self.assertEqual((everything["open"], everything["waiting"]), (1, 0))

    def test_a_plan_that_waits_for_approval_comes_first(self) -> None:
        self.new("first", "dev")
        self.new("second", "dev", session=S2)
        (self.folder("first") / "PLAN.md").write_text("# plan\n\nConnections: none\n", encoding="utf-8")
        self.stopped("first")  # the agent wrote the plan and stopped; while it is still at work the task shows as working
        result = self.listed()
        self.assertEqual([row["name"] for row in result["tasks"]], ["first", "second"])
        self.assertEqual(result["tasks"][0]["waiting"], "等你批准计划")
        self.assertEqual(result["waiting"], 1)
        confirm_requirement(self.root, f"{BASE}/first")
        digest = tasks.plan_digest(self.root, f"{BASE}/first")
        task_ops.approve_plan(self.root, f"{BASE}/first", reader=lambda _prompt: digest[:6], interactive=True, out=io.StringIO())
        found = self.listed()["tasks"][0]  # nobody told the agent: the task now waits for the person to say so
        self.assertEqual((found["waiting_why"], found["waiting"]), ("go-plan", "计划已批准：通知 agent 开始"))
        self.assertEqual(self.listed()["waiting"], 1)

    def test_running_tasks_come_after_the_waiting_ones_newest_update_first(self) -> None:
        """The board shows the list in this order and re-sorts nothing until the person picks a column (board.js)."""
        for name in ("old", "fresh", "waits", "aside"):
            self.new(name, "qa")
        for name, at in (("old", "2026-10-01T00:00:00+00:00"), ("fresh", "2026-10-02T00:00:00+00:00"), ("waits", "2026-09-01T00:00:00+00:00"), ("aside", "2026-10-03T00:00:00+00:00")):
            path = self.root / f"{BASE}/{name}" / ".task" / "task.json"
            data = json.loads(path.read_text(encoding="utf-8"))
            data["updated_at"] = at
            if name == "waits":
                data["waiting"] = {"why": "stopped", "since": "2026-09-01T00:00:00+00:00"}
            if name == "aside":
                data["paused"] = {"since": at}
            path.write_text(json.dumps(data), encoding="utf-8")
        names = [row["name"] for row in self.listed()["tasks"]]
        self.assertEqual(names, ["waits", "fresh", "old", "aside"])

    def test_only_a_task_whose_session_made_a_hook_call_lately_is_active(self) -> None:
        """`active` is what lets the board move a tag for work that is going on (and keep it still for one nobody works on)."""
        self.new("job", "qa")
        log = self.root / ".harness" / "runtime" / "logs" / "vscode" / f"{S1}.jsonl"
        self.assertTrue(log.is_file(), "the session has made hook calls")
        self.assertTrue(self.listed()["tasks"][0]["active"])
        old = time.time() - 3600
        os.utime(log, (old, old))
        self.assertFalse(self.listed()["tasks"][0]["active"])
        os.utime(log, None)
        with task_ops.locked(self.root, f"{BASE}/job") as data:
            data["paused"] = {"since": "2026-10-20T00:00:00+00:00"}
        self.assertFalse(self.listed()["tasks"][0]["active"], "a task put aside is not at work")

    def state(self, name: str = "job") -> str:
        return next(row for row in self.listed(*("--all",))["tasks"] if row["name"] == name)["state"]

    def test_the_state_of_a_task_is_one_of_seven_and_the_first_that_holds(self) -> None:
        """Design 1.5.16: closed, new, paused, waiting, working, quiet, unheld."""
        self.new("job", "qa")
        log = self.root / ".harness" / "runtime" / "logs" / "vscode" / f"{S1}.jsonl"
        self.assertEqual(self.state(), "working", "held, and a hook call a moment ago")
        old = time.time() - 3600
        os.utime(log, (old, old))
        self.assertEqual(self.state(), "quiet", "held, nothing for an hour, no mark")
        with task_ops.locked(self.root, f"{BASE}/job") as data:
            data["waiting"] = {"since": "2026-10-20T00:00:00+00:00", "why": "stopped"}
        self.assertEqual(self.state(), "waiting")
        with task_ops.locked(self.root, f"{BASE}/job") as data:
            data["paused"] = {"since": "2026-10-20T00:00:00+00:00"}
        self.assertEqual(self.state(), "paused", "put aside comes before waiting")
        self.cli_json("task", "close", "--task", "job")
        self.assertEqual(self.state(), "closed")

    def test_a_task_that_no_session_holds_is_unheld_and_says_for_how_long(self) -> None:
        self.new("first", "qa")
        self.new("second", "qa")  # the session of `first` moves on
        rows = {row["name"]: row for row in self.listed()["tasks"]}
        self.assertEqual((rows["first"]["state"], rows["first"]["held"]), ("unheld", False))
        self.assertIsNotNone(rows["first"]["unheld_s"])
        self.assertEqual((rows["second"]["state"], rows["second"]["held"]), ("working", True))
        self.assertNotIn("unheld_s", rows["second"])
        self.open("first")  # asked for by name again: held again, and the other one is let go
        rows = {row["name"]: row for row in self.listed()["tasks"]}
        self.assertEqual((rows["first"]["state"], rows["second"]["state"]), ("working", "unheld"))

    def test_a_state_file_that_is_gone_leaves_the_task_unheld(self) -> None:
        """What a reinstall without `runtime/` did: the task and its session no longer meet."""
        self.new("job", "qa")
        state = self.root / ".harness" / "runtime" / "state" / "vscode" / f"{S1}.json"
        state.unlink()
        self.assertEqual(self.state(), "unheld")

    def test_what_waits_for_the_person_stays_waiting_without_a_session(self) -> None:
        self.new("job", "rca")
        self.new("other", "qa")
        with task_ops.locked(self.root, f"{BASE}/job") as data:
            data["handoff"] = {"what": "tests", "since": "2026-10-20T00:00:00+00:00", "env": "DEV"}
        row = next(item for item in self.listed()["tasks"] if item["name"] == "job")
        self.assertEqual((row["state"], row["held"]), ("waiting", False))

    def test_the_list_is_in_the_order_of_the_states(self) -> None:
        for name in ("lost", "idle", "waits", "aside"):
            self.new(name, "qa", session=S2) if name != "lost" else self.new(name, "qa")
        with task_ops.locked(self.root, f"{BASE}/waits") as data:
            data["waiting"] = {"since": "2026-10-20T00:00:00+00:00", "why": "stopped"}
        with task_ops.locked(self.root, f"{BASE}/aside") as data:
            data["paused"] = {"since": "2026-10-20T00:00:00+00:00"}
        order = [(row["name"], row["state"]) for row in self.listed()["tasks"]]
        states = [state for _name, state in order]
        self.assertEqual(states, sorted(states, key=("waiting", "working", "quiet", "unheld", "paused").index), order)

    def busy(self, name: str = "job") -> bool:
        """Is the agent in the middle of a turn: the state is *working*."""
        return next(row for row in self.listed()["tasks"] if row["name"] == name)["state"] == "working"

    def stopped(self, name: str = "job") -> None:
        with task_ops.locked(self.root, f"{BASE}/{name}") as data:
            data["waiting"] = {"since": "2026-10-20T00:00:00+00:00", "why": "stopped"}

    def test_the_agent_is_busy_in_the_middle_of_a_turn_and_not_after_it_stopped(self) -> None:
        """`busy`: a session holds the task, made a hook call lately, and has not stopped since. The Stop hook leaves a mark; a prompt takes it away."""
        self.new("job", "qa")
        self.assertTrue(self.busy())
        self.stopped()
        self.assertFalse(self.busy(), "the Stop hook left its mark")
        self.hook(payload("UserPromptSubmit", S1, prompt="go on"))  # the person answered: the agent is at work again
        self.assertTrue(self.busy())
        log = self.root / ".harness" / "runtime" / "logs" / "vscode" / f"{S1}.jsonl"
        old = time.time() - 3600
        os.utime(log, (old, old))
        self.assertFalse(self.busy(), "no call for an hour: quiet, not at work")

    def test_a_plan_that_waits_for_the_person_is_still_at_work_until_the_agent_stops(self) -> None:
        """Working is the agent being in the middle of a turn. A plan written in that turn waits for approval, and shows as waiting when the agent has stopped."""
        self.new("job", "dev", "--tier", "full")
        (self.folder("job") / "PLAN.md").write_text("# Plan\n\n1. x\n", encoding="utf-8")
        row = self.listed()["tasks"][0]
        self.assertEqual((row["state"], row["waiting_why"], row["after_turn"]), ("working", "", "plan"))  # 1.8.49: it waits for nobody while the agent works
        self.stopped()
        row = self.listed()["tasks"][0]
        self.assertEqual((row["state"], row["waiting_why"]), ("waiting", "plan"))

    def test_the_agent_waiting_for_the_reviewer_is_still_at_work(self) -> None:
        """The reviewer runs for minutes and the agent makes no call meanwhile: the log of its session goes old, but the task is not quiet."""
        self.new("job", "qa")
        log = self.root / ".harness" / "runtime" / "logs" / "vscode" / f"{S1}.jsonl"
        old = time.time() - 3600
        os.utime(log, (old, old))
        self.assertFalse(self.busy())
        update_state(self.root, "vscode", S1, lambda state: state["subagents"]["active"].append({"agent_id": "reviewer@1", "agent_type": "reviewer", "at": time.time(), "awaiting_child": False}))
        self.assertTrue(self.busy(), "a subagent is running for the session")
        update_state(self.root, "vscode", S1, lambda state: state["subagents"]["active"].clear())  # SubagentStop, or the agent stopped
        self.assertFalse(self.busy())
        update_state(self.root, "vscode", S1, lambda state: state["subagents"]["active"].append({"agent_id": "reviewer@1", "agent_type": "reviewer", "at": time.time() - 7200, "awaiting_child": False}))
        self.assertFalse(self.busy(), "an entry older than core keeps it is not believed")

    def test_a_task_nobody_holds_or_put_aside_or_handed_over_is_not_busy(self) -> None:
        self.new("first", "qa")
        self.new("second", "qa")
        self.assertFalse(self.busy("first"), "no session holds it")
        self.assertTrue(self.busy("second"))
        with task_ops.locked(self.root, f"{BASE}/second") as data:
            data["paused"] = {"since": "2026-10-20T00:00:00+00:00"}
        self.assertFalse(self.busy("second"))

    def test_pause_and_autorun_are_refused_while_the_agent_is_at_work_unless_forced(self) -> None:
        from modules.task import autorun

        self.new("job", "qa")
        with self.assertRaises(CommandError) as caught:
            tasklife.pause(self.root, "job", interactive=True)
        self.assertIn("task pause", str(caught.exception))
        self.assertFalse(self.data().get("paused"))
        with self.assertRaises(CommandError):
            autorun.turn_on(self.root, "job", interactive=True)
        tasklife.pause(self.root, "job", interactive=True, force=True)
        self.assertTrue(self.data()["paused"])
        tasklife.resume(self.root, "job", interactive=True)
        self.stopped()
        tasklife.pause(self.root, "job", interactive=True)  # the agent stopped: no force needed
        self.assertTrue(self.data()["paused"])

    def test_a_run_that_waits_for_answers_is_a_live_run_on_the_row_and_off_work_leaves_it(self) -> None:
        """Row 4: the row says `autorun` for `on` and for `questions` (the super agent's `autorun off` reads it); `off` and none are false. Off work leaves a live run alone and names it."""
        self.new("job", "qa")
        self.stopped()
        for state, live in (("on", True), ("questions", True), ("off", False)):
            with task_ops.locked(self.root, f"{BASE}/job") as data:
                data["autorun"] = {"state": state}
            row = tasklife.task_row(self.root, f"{BASE}/job", self.data(), everything=False)
            self.assertIs(row["autorun"], live, state)
        with task_ops.locked(self.root, f"{BASE}/job") as data:
            data.pop("autorun")
        self.assertIs(tasklife.task_row(self.root, f"{BASE}/job", self.data(), everything=False)["autorun"], False)
        for state, left in (("questions", ["job"]), ("on", ["job"]), ("off", [])):
            with task_ops.locked(self.root, f"{BASE}/job") as data:
                data["autorun"] = {"state": state}
                data.pop("paused", None)
            done = tasklife.offwork(self.root, interactive=True)
            self.assertEqual(done["left_autorun"], left, state)
            self.assertEqual(bool(self.data().get("paused")), not left, state)

    def test_a_row_names_the_connections_open_to_the_agent_for_the_list_triangle(self) -> None:
        """1.9.2 (U2): the list row gets `open_conn` (the names, sorted) and `open_links` from the task.json already read: the orange triangle on the row. No key while nothing is open; none on a closed task."""
        self.new("job", "qa")
        self.stopped()
        row = lambda: tasklife.task_row(self.root, f"{BASE}/job", self.data(), everything=True)  # noqa: E731
        self.assertNotIn("open_conn", row())
        self.assertNotIn("open_links", row())
        with task_ops.locked(self.root, f"{BASE}/job") as data:
            data[tasklife.ALLOW_KEY] = {"sales-ist": {"at": utc_now(), "env": "ist"}, "walkdb-dev": {"at": utc_now(), "env": "dev"}}
            data[tasklife.LINKS_KEY] = {"at": utc_now()}
        self.assertEqual(row()["open_conn"], ["sales-ist", "walkdb-dev"])
        self.assertIs(row()["open_links"], True)
        with task_ops.locked(self.root, f"{BASE}/job") as data:
            data[tasklife.ALLOW_KEY] = {}
            data.pop(tasklife.LINKS_KEY)
        self.assertNotIn("open_conn", row())
        self.assertNotIn("open_links", row())
        with task_ops.locked(self.root, f"{BASE}/job") as data:
            data[tasklife.ALLOW_KEY] = {"walkdb-dev": {"at": utc_now(), "env": "dev"}}
            data["status"] = "closed"
        self.assertNotIn("open_conn", row())  # the switch ends with the task

    def test_an_approval_typed_in_a_terminal_waits_while_the_agent_is_at_work(self) -> None:
        from unittest import mock

        from modules.task import commands

        self.new("job", "qa")
        calls = []
        run = commands.guarded("task approve-plan", lambda a: calls.append(a) or {"ok": True})
        with mock.patch.object(commands, "repo_root", return_value=self.root), mock.patch.object(commands.approval, "is_person", return_value=True):
            with self.assertRaises(CommandError) as caught:
                run(argparse.Namespace(task="job", force=False))
            self.assertIn("task approve-plan", str(caught.exception))
            self.assertEqual(calls, [])
            self.assertEqual(run(argparse.Namespace(task="job", force=True)), {"ok": True})
            self.stopped()  # the agent stopped: the person decides
            self.assertEqual(run(argparse.Namespace(task="job", force=False)), {"ok": True})

    def test_a_person_at_a_terminal_cannot_close_a_task_at_work_but_the_agent_can(self) -> None:
        """The agent closes its own task when the person said yes (that is its turn); a person at a terminal is stopped, unless --force."""
        from unittest import mock

        from modules.task import commands

        self.new("job", "qa")
        args = argparse.Namespace(task="job", reason="", force=False)
        with mock.patch.object(commands, "repo_root", return_value=self.root):
            with mock.patch.object(commands.approval, "is_person", return_value=True):
                with self.assertRaises(CommandError):
                    commands.close_task(args)
                self.assertEqual(self.data()["status"], "open")
                self.assertEqual(commands.close_task(argparse.Namespace(task="job", reason="", force=True))["status"], "closed")
            self.open("job")
            with mock.patch.object(commands.approval, "is_person", return_value=False):
                self.assertEqual(commands.close_task(args)["status"], "closed")

    def test_a_stopped_runs_wait_ends_with_the_first_turn_after_it_and_the_next_wait_starts_at_its_own_turn_end(self) -> None:
        """1.9.3: autorun stopped, the person wrote again, the agent worked and stopped: the wait is a plain `stopped` from that turn end, not `autorun` from the stop (a work-PC task showed 33 min and 3 d 5 h)."""
        from modules.task import autorun

        self.new("job", "rca")
        with task_ops.locked(self.root, f"{BASE}/job") as data:
            data["autorun"] = {"state": "on"}
            autorun.stop_in(data, "agent", "the order did not start")  # after the task's own session pick-up, as in life
            old = data["autorun"]["stopped"]["at"]
        self.hook(payload("Stop", S1))  # the turn the run stopped in ends
        first = self.data("job")
        self.assertEqual((first["waiting"]["why"], first["autorun"]["stopped"]["at"]), ("stopped", old))
        row = self.listed()["tasks"][0]
        self.assertEqual((row["waiting_why"], row["waiting_since"]), ("autorun", old), "the first turn end after the stop is the run's wait, from the stop")
        self.hook(payload("UserPromptSubmit", S1, prompt="continue from batch 8"))
        self.assertIsNone(self.data("job")["waiting"])
        self.assertTrue(self.data("job")["autorun"]["stopped"]["answered"])
        self.hook(payload("Stop", S1))  # the agent worked and stopped again
        again = self.data("job")
        row = self.listed()["tasks"][0]
        self.assertEqual((row["waiting_why"], row["waiting_since"]), ("stopped", again["waiting"]["since"]))
        self.assertGreater(again["waiting"]["since"], old)
        self.assertLess(row["waited_s"], 120, "the wait counts from the turn end, not from the stop of the run")
        self.assertNotIn("autorun", row["waiting"].lower())

    def stopped_run(self, name: str = "job") -> str:
        from modules.task import autorun

        self.new(name, "rca")
        with task_ops.locked(self.root, f"{BASE}/{name}") as data:
            data["autorun"] = {"state": "on"}
            autorun.stop_in(data, "agent", "the order did not start")
            at = data["autorun"]["stopped"]["at"]
        self.hook(payload("Stop", S1))  # the turn the run stopped in ends
        self.assertEqual(self.listed()["tasks"][0]["waiting_why"], "autorun")
        return at

    def test_a_stopped_runs_wait_is_answered_too_when_the_person_goes_on_in_a_new_chat(self) -> None:
        """1.9.3 (acceptance 2b): the person's message goes into a NEW chat; its prompt hook has no task yet and the agent runs `task open`. That pick-up clears the mark: it answers the stop as the prompt hook does."""
        old = self.stopped_run()
        self.hook(payload("UserPromptSubmit", S2, prompt="go on in this new chat"))
        self.open("job", S2)
        self.assertTrue(self.data("job")["autorun"]["stopped"]["answered"])
        self.hook(payload("Stop", S2))
        row = self.listed()["tasks"][0]
        self.assertEqual((row["waiting_why"], row["waiting_since"]), ("stopped", self.data("job")["waiting"]["since"]))
        self.assertGreater(row["waiting_since"], old)
        self.assertNotIn("autorun", row["waiting"].lower())

    def test_a_record_from_before_1_9_3_with_a_later_pick_up_is_read_as_answered(self) -> None:
        """1.9.3 (acceptance 2c): no `answered` stamp, but a session picked the task up after the stop: the person came back. A record with no such fact (the same chat; the prompt hook keeps no time in the task) stays the run's wait."""
        old = self.stopped_run()
        self.open("job", S2)
        with task_ops.locked(self.root, f"{BASE}/job") as data:
            data["autorun"]["stopped"].pop("answered")  # as 1.9.2 wrote it
        self.hook(payload("Stop", S2))
        again = self.data("job")
        self.assertNotIn("answered", again["autorun"]["stopped"])
        row = self.listed()["tasks"][0]
        self.assertEqual(row["waiting_why"], "stopped")
        self.assertEqual(row["waiting_since"], again["waiting"]["since"])
        with task_ops.locked(self.root, f"{BASE}/job") as data:
            data["sessions"] = [item for item in data["sessions"] if item["at"] <= old]  # no pick-up after the stop
        self.assertEqual(self.listed()["tasks"][0]["waiting_why"], "autorun")

    def test_a_reopened_task_answers_a_stopped_run_too(self) -> None:
        from modules.task import taskreopen  # noqa: F401 - the shared helper is `task_ops.clear_waiting`

        data = {"waiting": {"since": "x", "why": "stopped"}, "autorun": {"state": "off", "stopped": {"why": "done", "at": "a"}}}
        self.assertTrue(task_ops.clear_waiting(data))
        self.assertIsNone(data["waiting"])
        self.assertIn("answered", data["autorun"]["stopped"])

    def test_a_stop_of_a_run_nobody_has_answered_keeps_its_wait_through_a_second_stop_mark(self) -> None:
        """The mark of the same turn written twice (the second Stop of a block) is still the first turn end: the run's wait stays."""
        from modules.task import autorun

        self.new("job", "rca")
        with task_ops.locked(self.root, f"{BASE}/job") as data:
            data["autorun"] = {"state": "on"}
            autorun.stop_in(data, "agent")
        self.hook(payload("Stop", S1))
        self.hook(payload("Stop", S1))
        self.assertEqual(self.listed()["tasks"][0]["waiting_why"], "autorun")

    def test_a_handoff_of_tests_is_what_the_board_says_until_it_is_cleared(self) -> None:
        self.new("job", "test")
        (self.folder() / "TEST-GUIDE.md").write_text("# guide\n\n## DEV\n\nRun it.\n", encoding="utf-8")  # the hand-over needs the part of its environment
        found = self.cli_json("task", "handoff", "tests", "--env", "DEV", "--task", "job")
        self.assertEqual((found["handoff"], found["env"]), ("tests", "DEV"))
        row = self.listed()["tasks"][0]
        self.assertEqual((row["waiting_why"], row["waiting"]), ("tests", "等你的测试结果（DEV）"))
        self.assertEqual(self.listed()["waiting"], 1)
        with task_ops.locked(self.root, f"{BASE}/job") as data:  # the agent stops: that must not hide what the person is to do
            data["waiting"] = {"since": "2026-10-20T00:00:00+00:00", "why": "stopped"}
        self.assertEqual(self.listed()["tasks"][0]["waiting_why"], "tests")
        self.cli_json("task", "handoff", "clear", "--task", "job")
        self.assertEqual(self.listed()["tasks"][0]["waiting_why"], "stopped", "what is left is the plain stop of the agent")
        self.assertEqual([item["what"] for item in self.data("job")["events"] if item["what"].startswith("handoff")], ["handoff", "handoff-clear"])

    def test_a_handoff_asks_for_an_environment_and_is_cleared_only_when_there_is_one(self) -> None:
        self.new("job", "test")
        self.refused("task", "handoff", "tests", "--env", " ", "--task", "job")
        self.refused("task", "handoff", "tests", "--env", "x" * 41, "--task", "job")
        self.refused("task", "handoff", "clear", "--task", "job")
        (self.folder() / "TEST-GUIDE.md").write_text("# guide\n\n## UAT\n\nRun it.\n", encoding="utf-8")
        self.cli_json("task", "handoff", "tests", "--env", "UAT", "--task", "job")
        with task_ops.locked(self.root, f"{BASE}/job") as data:
            data["paused"] = {"since": "2026-10-20T00:00:00+00:00"}
        self.assertEqual(self.listed()["tasks"][0]["waiting"], "", "a task put aside waits for nobody")

    def test_a_task_name_a_terminal_would_read_as_a_command_is_refused_with_a_name_to_use(self) -> None:
        for bad in ("sales&load", "a b", "fix(1)", "x^y", "100%", "a;b", "$HOME", "it's", "a=b", "a:b", "he said \"x\"", "a,b", "a`b"):
            said = self.refused("task", "new", bad, "--kind", "qa", "--session-id", S1)
            self.assertIn("任务名", said, bad)
        self.assertIn("`sales-load`", self.refused("task", "new", "sales&load", "--kind", "qa", "--session-id", S1))
        self.assertIn("`a-b`", self.refused("task", "new", "a b", "--kind", "qa", "--session-id", S1))
        self.assertEqual(self.listed("--all")["tasks"], [], "nothing was made")
        for good in ("sales-daily-load-v2", "q3-sales", "a1b-c-d"):
            self.new(good, "qa")

    def test_a_dry_run_and_a_broken_promote_are_named(self) -> None:
        self.new("job", "dev")
        self.stopped()  # 1.8.49: a list shows a wait once the agent has stopped
        for state, text in (("dry_run", "等你批准 promote (write-back repo)"), ("partial", "promote 中途出错，等你还原仓库")):
            with task_ops.locked(self.root, f"{BASE}/job") as data:
                data["promote"] = {"state": state}
            self.assertEqual(self.listed()["tasks"][0]["waiting"], text)

    def test_an_approved_promote_is_no_longer_waiting_for_the_person(self) -> None:
        self.new("job", "dev")
        with task_ops.locked(self.root, f"{BASE}/job") as data:
            data["promote"] = {"state": "dry_run", "approved_plan_sha256": "abc"}
        self.assertNotEqual(self.listed()["tasks"][0]["waiting"], "等你批准 promote")

    def test_a_folder_that_was_never_picked_up_is_listed_as_new(self) -> None:
        (self.root / BASE / "hand").mkdir(parents=True)
        self.new("fresh", "qa")
        rows = {row["name"]: row for row in self.listed()["tasks"]}
        self.assertEqual(rows["hand"]["status"], "new")
        self.assertEqual(rows["fresh"]["status"], "open")

    def test_the_list_reads_the_state_not_the_markdown(self) -> None:
        self.new("job", "qa")
        (self.folder() / "TASK.md").write_text("- **种类**：开发\n- **状态**：做完\n", encoding="utf-8")
        row = self.listed()["tasks"][0]
        self.assertEqual((row["kind"], row["status"]), ("qa", "open"))


class RequirementFileTests(LifeCase):
    """REQ.md is the agent's to write and keep up to date; REQ/ holds the person's own documents (decided 2026-10-10)."""

    def test_a_medium_task_gets_the_file_with_its_sections(self) -> None:
        self.new()
        text = (self.folder() / "REQ.md").read_text(encoding="utf-8")
        self.assertIn("# REQ：job", text)
        for heading in ("## 要做什么", "## 做完的标准", "## 变更记录", "用户确认"):
            self.assertIn(heading, text)

    def test_the_agent_writes_the_file_and_not_the_folder(self) -> None:
        self.new()
        self.assertEqual(self.write(f"{BASE}/job/REQ.md"), {})
        self.assertEqual(self.write(f"{BASE}/job/REQ/brd.md")["permissionDecision"], "deny")

    def test_a_light_task_has_neither(self) -> None:
        self.new("quick", "qa")
        self.assertEqual(self.names("quick"), {"TASK.md", ".task"})

    def test_nothing_stores_the_users_prompts_for_the_task(self) -> None:
        self.hook(payload("UserPromptSubmit", S1, prompt="x" * 200 + " 秘密的表名 t_secret"))
        self.new()
        state = json.loads(self.state_file(S1).read_text(encoding="utf-8"))
        self.assertNotIn("prompts", state)
        self.assertNotIn("秘密", json.dumps(state, ensure_ascii=False))
        self.assertNotIn("t_secret", json.dumps(self.session_log(S1), ensure_ascii=False))
        self.assertEqual([path.name for path in (self.folder() / "REQ").iterdir()], [])

    def test_the_next_step_says_to_write_the_requirement_down(self) -> None:
        self.assertIn(f"{BASE}/job/REQ.md", self.new()["next"])
        self.assertNotIn("REQ.md", self.new("quick", "qa")["next"])

    def test_a_qa_task_is_delivered_once_answered(self) -> None:
        """A look at a server is a Q&A: the agent answers, writes it down and delivers it; it never closes the task (C13: the person accepts)."""
        self.assertIn("task deliver --task quick", self.new("quick", "qa")["next"])
        self.assertNotIn("task close", self.new()["next"])


class HeldCallStopTests(LifeCase):
    """LW-3: a call of this prompt waits for the person's approval and the agent ends its turn without waiting for it: one reminder at Stop, with the wait to run."""

    COMMAND = 'tk comment T-7 "PR 12 merged"'

    def setUp(self) -> None:
        super().setUp()
        from core import approvals

        self.approvals = approvals
        self.new()
        self.prompt()

    def prompt(self, text: str = "post the comment") -> None:
        self.hook(payload("UserPromptSubmit", S1, prompt=text))

    def hold(self, command: str = "", ago: float = 0.0) -> str:
        return self.approvals.request(self.root, "vscode", S1, command or self.COMMAND, 10, now=time.time() - ago, file=self.approvals.ACTIONS, extra={"system": "tickets", "verb": "write", "task": self.data()["task"]})

    def mark(self, code: str, state: str, lap: bool = False) -> None:
        self.assertTrue(self.approvals.wait_mark(self.root, code, state, 10, file=self.approvals.ACTIONS, lap=lap))

    def stop(self, active: bool = False) -> Dict[str, Any]:
        return self.hook(payload("Stop", S1, stop_hook_active=active))

    def test_a_held_call_nobody_waits_for_is_reminded_once(self) -> None:
        code = self.hold()
        first = self.stop()
        self.assertEqual(first["decision"], "block")
        self.assertIn(f"wait --approval {self.approvals.ref_of(self.root, code, file=self.approvals.ACTIONS)}", first["reason"])  # 1.9.2 (U12): the handle of the call
        self.assertNotIn(code, first["reason"], "the code the person types is not in what the agent reads")
        self.assertIn("tk comment T-7", first["reason"])
        self.assertEqual(self.stop(active=True), {}, "the second Stop of the block goes through")
        self.assertEqual(self.stop(), {}, "said once for this prompt, not in a loop")
        self.assertIn("held_call_not_waited", [row.get("kind") for row in self.session_log(S1)])

    def test_two_held_calls_are_one_reminder(self) -> None:
        self.hold()
        self.hold("tk close T-8")
        first = self.stop()
        self.assertEqual(first["decision"], "block")
        self.assertEqual(self.stop(), {})

    def test_no_held_call_nothing_said(self) -> None:
        self.assertEqual(self.stop(), {})
        code = self.hold()
        self.approvals.approve(self.root, code, 10, file=self.approvals.ACTIONS)
        self.assertEqual(self.stop(), {}, "a call the person has decided on waits for nobody")

    def test_a_call_whose_laps_are_used_up_is_not_asked_for_again(self) -> None:
        """The wait itself told the agent to end its turn: the hook must not send it back."""
        code = self.hold()
        for _lap in range(3):
            self.mark(code, "lap", lap=True)
        self.mark(code, "timeout", lap=True)
        self.assertEqual(self.stop(), {})

    def test_a_lap_that_ended_with_more_to_go_is_asked_for(self) -> None:
        code = self.hold()
        self.mark(code, "lap", lap=True)
        self.assertEqual(self.stop()["decision"], "block", "it was told to wait once more and ends its turn")

    def test_a_wait_that_runs_now_is_left_alone(self) -> None:
        self.mark(self.hold(), "running")
        self.assertEqual(self.stop(), {})

    def test_a_call_from_before_the_persons_last_message_is_left_alone(self) -> None:
        self.hold(ago=3600)
        self.assertEqual(self.stop(), {}, "the person has spoken since: they know it waits")

    def cancel_at(self, seconds_ago: float) -> None:
        """Copilot's record of a prompt the person cancelled (Stop in the chat): a cancel fires no Stop hook."""
        def at(back: float) -> str:
            return datetime.fromtimestamp(time.time() - back, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"

        rows = [{"type": "user.message", "data": {}, "timestamp": at(seconds_ago + 2)}, {"type": "assistant.turn_start", "data": {}, "timestamp": at(seconds_ago + 1)},
                {"type": "abort", "data": {"reason": "user_initiated"}, "timestamp": at(seconds_ago)}, {"type": "assistant.turn_end", "data": {}, "timestamp": at(seconds_ago - 0.1)}]
        folder = Path(self.env["COPILOT_HOME"]) / "session-state" / S1
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "events.jsonl").write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")

    def test_stop_ends_the_wait_on_a_held_call_in_every_view_d12(self) -> None:
        """B7: the agent sat in `harness wait --approval` on a held call, the person pressed Stop: the row said an outside call waits for approval while the page said stopped."""
        code = self.hold(ago=240)
        self.mark(code, "running")  # its beat is fresh: the wait runs (it dies with the cancelled turn, but the beat has not gone stale yet)
        with mock.patch.dict(os.environ, {"COPILOT_HOME": self.env["COPILOT_HOME"]}):
            row = tasklife.task_row(self.root, self.data()["task"], self.data())
            self.assertEqual(row["waiting_why"], "outbox", "before the Stop it waits on the call")
            time.sleep(0.05)
            self.cancel_at(0)  # the cancel is after the last beat
            row = tasklife.task_row(self.root, self.data()["task"], self.data())
        self.assertEqual((row["waiting_why"], row["state"]), ("cancelled", "waiting"))
        self.assertTrue(tasklife.outbox.pending_for(self.root, self.data()["task"]), "the call stays in the outbox for the person")

    def test_a_call_of_another_task_is_not_this_ones(self) -> None:
        self.approvals.request(self.root, "vscode", S2, self.COMMAND, 10, file=self.approvals.ACTIONS, extra={"task": "some/other"})
        self.assertEqual(self.stop(), {})

    def test_a_delivered_task_is_not_sent_back_to_wait(self) -> None:
        self.cli_json("task", "deliver", "--task", "job", "--summary", "RCA done. Look at RCA.md.")
        self.hold()
        self.assertEqual(self.stop(), {})

    def test_the_persons_next_message_gives_the_laps_back(self) -> None:
        code = self.hold()
        for _lap in range(4):
            self.mark(code, "timeout", lap=True)
        self.prompt("I am back, wait for me")
        entry = self.approvals.find(self.root, code, 10, file=self.approvals.ACTIONS)
        self.assertEqual(entry["wait"]["laps"], 0)
        self.prompt("/harness-ask what waits?")
        self.assertEqual(self.stop(), {}, "and that older call is not asked for at Stop")


class RelayReminderTests(LifeCase):
    """Files of the task were written in this prompt and TASK.md was not: one reminder at Stop (M11-8)."""

    def done(self, relative: str, session: str = S1) -> None:
        data = payload("PostToolUse", session, tool_name="Write", tool_input={"path": f"{self.base}/{relative}", "file_text": "x"},
                       tool_result={"result_type": "success", "text_result_for_llm": "ok"})
        data["cwd"] = self.base
        self.hook(data)

    def stop(self, session: str = S1, active: bool = False) -> Dict[str, Any]:
        return self.hook(payload("Stop", session, stop_hook_active=active))

    def test_a_write_of_req_or_plan_is_noted_once_a_prompt_and_the_task_time_stays(self) -> None:
        """1.6.109: the moments the report cuts its stages at (the plan begins, the requirement changes again)."""
        self.new("job", "dev")
        before = self.data()["updated_at"]
        for relative in ("REQ.md", "REQ.md", "PLAN.md", "RCA.md", "PLAN.md"):
            self.done(f"{BASE}/job/{relative}")
        self.assertEqual([item["doc"] for item in self.data()["doc_writes"]], ["req", "plan"])
        self.assertEqual(self.data()["updated_at"], before)  # bookkeeping, not something the person did: the row does not light up
        self.hook(payload("UserPromptSubmit", S1, prompt="the requirement changed"))
        self.done(f"{BASE}/job/REQ.md")
        self.assertEqual([item["doc"] for item in self.data()["doc_writes"]], ["req", "plan", "req"])

    def test_a_write_without_the_task_file_is_reminded_once(self) -> None:
        self.new()
        self.done(f"{BASE}/job/RCA.md")
        first = self.stop()
        self.assertEqual(first["decision"], "block")
        self.assertIn(f"{BASE}/job/TASK.md", first["reason"])
        self.assertEqual(self.stop(active=True), {})
        self.assertEqual(self.stop(), {})  # said once for this prompt
        self.assertIn("task_file_not_updated", [row.get("kind") for row in self.session_log(S1)])

    def test_the_fed_back_reminder_does_not_start_a_new_count(self) -> None:
        self.new()
        self.done(f"{BASE}/job/RCA.md")
        reason = self.stop()["reason"]
        self.hook(payload("UserPromptSubmit", S1, prompt=reason))
        self.assertEqual(self.stop(), {})

    def test_a_delivery_writes_the_status_line_itself_so_stop_asks_for_no_task_file(self) -> None:
        """C12 RB-N4: the agent delivered, the Stop hook sent it back to write TASK.md, and that was one more turn (a premium request) for every delivery."""
        self.new("job", "rca")
        self.done(f"{BASE}/job/RCA.md")
        self.cli_json("task", "deliver", "--task", "job", "--summary", "RCA done. Look at RCA.md.")
        self.assertEqual(self.stop(), {})
        status = next(line for line in (self.folder() / "TASK.md").read_text(encoding="utf-8").splitlines() if line.startswith(("- **Status", "- **状态")))
        self.assertIn(messages.text("accept.status.delivered", date=utc_now()[:10]), status)
        self.assertNotIn("task_file_not_updated", [row.get("kind") for row in self.session_log(S1)])
        self.hook(payload("UserPromptSubmit", S1, prompt="not yet: add the numbers"))  # the person's next message takes the delivery away
        self.done(f"{BASE}/job/RCA.md")
        self.assertEqual(self.stop()["decision"], "block", "work after that is asked for again")

    def test_updating_the_task_file_is_enough(self) -> None:
        self.new()
        self.done(f"{BASE}/job/RCA.md")
        self.done(f"{BASE}/job/TASK.md")
        self.assertEqual(self.stop(), {})

    def test_nothing_written_nothing_said(self) -> None:
        self.new()
        self.assertEqual(self.stop(), {})
        self.done("README.md")  # outside the task
        self.assertEqual(self.stop(), {})

    def test_the_next_prompt_counts_again(self) -> None:
        self.new()
        self.done(f"{BASE}/job/RCA.md")
        self.stop()
        self.hook(payload("UserPromptSubmit", S1, prompt="go on"))
        self.assertEqual(self.stop(), {})
        self.done(f"{BASE}/job/RCA.md")
        self.assertEqual(self.stop()["decision"], "block")

    def test_a_task_without_a_task_file_and_a_session_without_a_task_are_left_alone(self) -> None:
        (self.root / BASE / "hand").mkdir(parents=True)  # a folder the person made: no TASK.md
        self.open("hand")
        self.done(f"{BASE}/hand/notes.md")
        self.assertEqual(self.stop(), {})
        self.done("README.md", S2)
        self.assertEqual(self.stop(S2), {})

    # 2026-12-16: the files are looked at, not the tool. A shell command writes with no path in its input, so the hook never saw those writes.
    def filled(self, name: str = "job") -> None:
        """TASK.md as the agent left it in an earlier turn: the four lines written, and everything in the folder older than the next prompt."""
        path = self.folder(name) / "TASK.md"
        path.write_text(re.sub(r"(?m)^(- \*\*[^*]+\*\*\s*[:\uff1a]\s*)<[^>]+>\s*$", r"\1written", path.read_text(encoding="utf-8")), encoding="utf-8")
        for item in self.folder(name).rglob("*"):
            if item.is_file():
                os.utime(str(item), (time.time() - 600, time.time() - 600))

    def turn(self, *shell: str, name: str = "job") -> Dict[str, Any]:
        """One prompt in which a shell command (no tool path for the hook) writes the files `shell`, then Stop."""
        self.hook(payload("UserPromptSubmit", S1, prompt="go on"))
        for relative in shell:
            path = self.folder(name) / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            before = path.read_text(encoding="utf-8") if path.is_file() else ""
            path.write_text(before + "\nby a shell command\n", encoding="utf-8")
        return self.stop()

    def test_a_task_file_written_with_a_shell_command_counts_as_updated(self) -> None:
        self.new()
        self.filled()
        self.assertEqual(self.turn("RCA.md", "TASK.md"), {})
        self.hook(payload("UserPromptSubmit", S1, prompt="go on"))
        self.done(f"{BASE}/job/RCA.md")  # the work with the edit tool, TASK.md with the shell: the false reminder seen on real Copilot
        path = self.folder() / "TASK.md"
        path.write_text(path.read_text(encoding="utf-8") + "\nmore\n", encoding="utf-8")
        self.assertEqual(self.stop(), {})

    def test_work_written_with_a_shell_command_is_reminded_too(self) -> None:
        for relative in ("RCA.md", "TODO.md", "LOG.md", "DEV/repo/load.sql"):
            with self.subTest(relative):
                name = "job-" + re.sub(r"[^a-z]", "", relative.lower())
                self.new(name)
                self.filled(name)
                said = self.turn(relative, name=name)
                self.assertEqual(said.get("decision"), "block", relative)
                self.assertIn(f"{BASE}/{name}/TASK.md", said["reason"])
                self.assertEqual(self.stop(), {}, "once a prompt")

    def test_a_step_the_run_parked_itself_is_not_the_agent_s_work(self) -> None:
        self.new("job", "dev")
        self.filled()
        path = self.folder() / ".task" / "task.json"
        path.write_text(json.dumps(dict(self.data(), autorun={"state": "off"})), encoding="utf-8")
        self.assertEqual(self.turn("TODO.md"), {}, "autorun writes `[?]` and the notes of a step into TODO.md at Stop")
        self.assertEqual(self.turn("RCA.md").get("decision"), "block", "a result file still counts")

    def test_what_is_no_work_of_the_agent_is_not_reminded(self) -> None:
        self.new()
        self.filled()
        for relative in ("REQ/spec.md", "REF/note.md", "INBOX/out.txt", "REVIEW/round-1/report.md", "PROMOTE-PLAN.diff", "CHANGES.diff", ".task/x.json", "DEV/repo/__pycache__/a.pyc"):
            self.assertEqual(self.turn(relative), {}, relative)

    def test_a_turn_that_only_made_the_task_is_not_reminded_and_work_in_it_is(self) -> None:
        self.hook(payload("UserPromptSubmit", S1, prompt="look into the late orders"))
        self.new("fresh")  # the command wrote TASK.md, REQ.md and LOG.md: not the agent's work, and TASK.md is still the template
        self.assertEqual(self.stop(), {})
        self.hook(payload("UserPromptSubmit", S1, prompt="another one"))
        self.new("busy")
        path = self.folder("busy") / "RCA.md"
        path.write_text("x", encoding="utf-8")
        os.utime(str(path), (time.time() + 30, time.time() + 30))  # the agent's next call comes some time after the command
        self.assertEqual(self.stop().get("decision"), "block", "TASK.md still holds the template's text: it was made in this turn, not updated")

    def test_the_reminder_says_rewrite_and_one_line(self) -> None:
        text = {language: json.loads((ENGINE / "core" / f"messages.{language}.json").read_text(encoding="utf-8"))["task.relay.update"] for language in ("en", "zh")}
        for part in ("Rewrite", "do not append", "LOG.md", "one line", "do not repeat"):
            self.assertIn(part, text["en"])
        self.new()
        self.filled()
        self.assertEqual(self.turn("RCA.md")["reason"], messages.text("task.relay.update", task=f"{BASE}/job"))

    def test_the_template_says_rewrite(self) -> None:
        folder = self.root / ".harness" / "contracts" / "templates" / "task"
        self.assertIn("rewrite the old lines", (folder / "en" / "TASK.md").read_text(encoding="utf-8"))
        self.assertIn("\u6539\u5199", (folder / "zh" / "TASK.md").read_text(encoding="utf-8"))

    def test_the_policy_switches_it_off(self) -> None:
        path = self.root / ".harness" / "policies" / "task.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["task_file_reminder"] = False
        path.write_text(json.dumps(data), encoding="utf-8")
        self.new()
        self.done(f"{BASE}/job/RCA.md")
        self.assertEqual(self.stop(), {})


class PromptRuleTests(LifeCase):
    def test_a_session_without_a_task_is_pointed_at_the_skill(self) -> None:
        context = self.hook(payload("UserPromptSubmit", S1, prompt="next"))["additionalContext"]
        self.assertIn("harness-my-task", context)
        self.assertIn(f"当前会话 id：{S1}", context)
        self.assertNotIn("current_tasks", context)
        self.assertNotIn("Level", context)

    def test_a_session_without_a_task_is_told_which_tasks_are_open(self) -> None:
        self.assertNotIn("没关闭的任务", self.hook(payload("UserPromptSubmit", S2, prompt="hello"))["additionalContext"])
        self.new("order-delay", "rca")
        self.new("done-one", "qa")
        self.cli_json("task", "close", "--task", "done-one")
        context = self.hook(payload("UserPromptSubmit", S2, prompt="接着做那个任务，做到哪了"))["additionalContext"]
        self.assertIn("没关闭的任务（1 个）：order-delay（RCA）", context)
        self.assertIn("task open <任务名>", context)
        self.assertNotIn("done-one", context)
        self.assertIn("哪怕只是问做到哪了", context)

    def test_the_task_scope_says_search_tools_do_not_see_the_folder(self) -> None:
        self.new()
        self.assertIn("搜不到", self.hook(payload("UserPromptSubmit", S1, prompt="next"))["additionalContext"])

    def test_a_session_with_a_task_is_told_to_read_the_task_file_first(self) -> None:
        self.new()
        context = self.hook(payload("UserPromptSubmit", S1, prompt="next"))["additionalContext"]
        self.assertIn(f"任务：{BASE}/job（RCA，中档）", context)
        self.assertIn(f"先读 {BASE}/job/TASK.md", context)
        self.assertIn("需求写在 REQ.md", context)
        self.assertIn("直接下的指令", context)  # found in the hand test: an instruction that changes the requirement goes into REQ.md first
        self.assertNotIn("Task Level", context)

    def test_a_folder_without_the_task_files_has_the_plain_head(self) -> None:
        (self.root / BASE / "hand").mkdir(parents=True)
        self.open("hand")
        context = self.hook(payload("UserPromptSubmit", S1, prompt="next"))["additionalContext"]
        self.assertIn(f"任务：{BASE}/hand，第 1 轮", context)
        self.assertNotIn("TASK.md，再按", context)
        self.assertNotIn("直接下的指令", context)  # no REQ.md there


class Clock:
    """A clock the test moves."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def tick(self, seconds: float) -> None:
        self.now += seconds


STOP_MARK = "2026-12-02T10:00:00+00:00"


def shown_row(state: str = "quiet", why: str = "", chat: Any = None, **more: Any) -> Dict[str, Any]:
    """A row as the board's steps leave it, before `Shown.decide` (the chat already brought in)."""
    found: Dict[str, Any] = {"task": f"{BASE}/job", "name": "job", "status": "open", "kind": "dev", "state": state, "waiting_why": why, "waiting_since": STOP_MARK if why else "", "waiting_from": STOP_MARK if why else "",
                             "waiting": "text" if why else "", "waited_s": 5 if why else None, "paused_since": "", "active": state == "working", "chat": chat if chat is not None else {"bound": False}, "actions": []}
    found.update(more)
    return found


BUSY = {"bound": True, "state": "busy", "started_at": "2026-12-02T10:05:00+00:00"}
IDLE = {"bound": True, "state": "idle"}


class ShownTests(unittest.TestCase):
    """1.9.2 (U8): one display state per task, from the two sources, once; the fields every place draws."""

    def setUp(self) -> None:
        self.clock = Clock()
        self.shown = tasklife.Shown(clock=self.clock, wall=self.clock)

    def decide(self, row: Dict[str, Any], files: bool = False, **more: Any) -> Dict[str, Any]:
        self.shown.decide(row, files, **more)
        return row

    def pair(self, row: Dict[str, Any]) -> Any:
        return (row["state"], row["state_why"])

    def test_the_states_and_their_reasons(self) -> None:
        cases = [
            (shown_row("quiet"), ("quiet", "quiet")),
            (shown_row("unheld"), ("unheld", "no-session")),
            (shown_row("paused", paused_since=STOP_MARK), ("paused", "paused")),
            (shown_row("waiting", "stopped", IDLE), ("waiting", "stopped")),
            (shown_row("waiting", "accept", IDLE), ("waiting", "accept")),
            (shown_row("waiting", "go-plan"), ("waiting", "go-plan")),  # a go mark nobody sent on is a wait, as the list says
            (shown_row("waiting", "asking", IDLE), ("waiting", "asking")),
            (shown_row("working", "", BUSY), ("working", "turn")),
            (shown_row("working", "", {"bound": False}), ("working", "log")),
            (shown_row("working", "", BUSY, starting={"what": "go", "since": STOP_MARK, "late": False}), ("working", "starting")),
            (shown_row("error", "", {"bound": True, "state": "error"}), ("error", "error")),
            (shown_row("closed", status="closed"), ("closed", "closed")),
        ]
        for row, want in cases:
            self.assertEqual(self.pair(self.decide(row)), want, row["state"] + "/" + row["waiting_why"])

    def test_a_busy_chat_with_a_blocking_wait_is_waiting_for_every_reader(self) -> None:
        """Mismatch 4: a held call, a question or a confirmation holds the agent: the person has something to do, the row says waiting, not working."""
        for why in tasklife.BLOCKING_WAITS:
            row = self.decide(shown_row("working", why, BUSY))
            self.assertEqual((self.pair(row), row["active"], row["working_since"], tasklife.view_state(row)), ((("waiting", why)), False, "", ("waiting", why)), why)

    def test_a_row_the_board_did_not_decide_is_read_the_same_way(self) -> None:
        for row in (shown_row("working", "outbox", BUSY), shown_row("quiet"), shown_row("working", "", BUSY), shown_row("waiting", "plan", IDLE)):
            plain = tasklife.view_state(dict(row))
            self.assertEqual(plain, self.pair(self.decide(row)))

    def test_the_version_grows_only_when_the_state_or_its_reason_changes(self) -> None:
        first = self.decide(shown_row("working", "", BUSY))
        again = self.decide(shown_row("working", "", BUSY))
        self.assertEqual(first["state_v"], again["state_v"])
        self.clock.tick(30)
        self.assertEqual(self.decide(shown_row("working", "", BUSY))["state_v"], first["state_v"])  # time alone changes nothing
        other = self.decide(shown_row("waiting", "stopped", IDLE))
        self.assertGreater(other["state_v"], first["state_v"])
        why = self.decide(shown_row("waiting", "accept", IDLE))
        self.assertGreater(why["state_v"], other["state_v"])  # the reason is part of the state
        self.assertGreater(tasklife.Shown().seq, int(time.time() * 1000) - 5000)  # a version of this run starts from the time: a restart never goes back

    def test_the_end_of_a_turn_is_held_while_only_one_source_says_so_and_never_flashes(self) -> None:
        shown = self.decide(shown_row("working", "", BUSY), True)
        # B says idle first (the Stop hook's mark is not there yet; the hook log still says at work)
        for step in (0.0, 0.6, 0.9):
            self.clock.tick(step)
            row = self.decide(shown_row("quiet", "", IDLE), True)
            self.assertEqual((self.pair(row), row["state_v"], row["active"]), (("working", "turn"), shown["state_v"], True), step)
        self.clock.tick(0.6)  # 2 s of B alone: the row follows it
        self.assertEqual(self.pair(self.decide(shown_row("quiet", "", IDLE), True)), ("quiet", "quiet"))

    def test_a_chat_idle_from_the_start_or_a_row_only_the_files_call_working_is_not_held(self) -> None:
        """1.6.105: an idle chat wins over the hook log at once; the hold is for a turn the board saw running."""
        shown = tasklife.Shown(clock=self.clock, wall=self.clock)
        shown.decide(shown_row("working", "", {"bound": False}), True)  # only the log said working (no chat yet)
        row = shown_row("quiet", "", IDLE)
        shown.decide(row, True)
        self.assertEqual((row["state"], row["active"]), ("quiet", False))
        idle_first = tasklife.Shown(clock=self.clock, wall=self.clock)
        idle_first.decide(shown_row("working", "", IDLE), True)
        row = shown_row("quiet", "", IDLE)
        idle_first.decide(row, True)
        self.assertEqual((row["state"], row["active"]), ("quiet", False))
        self.decide(shown_row("working", "", BUSY), True)  # a turn the board saw: held
        self.assertEqual(self.decide(shown_row("quiet", "", IDLE), True)["state"], "working")

    def test_both_sources_agreeing_end_the_turn_at_once(self) -> None:
        self.decide(shown_row("working", "", BUSY), True)
        self.clock.tick(0.1)
        row = self.decide(shown_row("waiting", "stopped", IDLE), False)  # B idle and the Stop mark is there
        self.assertEqual(self.pair(row), ("waiting", "stopped"))

    def test_the_stop_mark_first_waits_for_the_chat_for_two_seconds(self) -> None:
        self.decide(shown_row("working", "", BUSY), True)
        self.clock.tick(0.2)
        row = self.decide(shown_row("waiting", "stopped", BUSY, waiting_since="2026-12-02T10:05:01+00:00", actions=[{"action": "approve-plan"}, {"action": "steer"}]), False)
        self.assertEqual((self.pair(row), row["waiting_why"], row["waiting"], row["after_turn"], [item["action"] for item in row["actions"]]), (("working", "turn"), "", "", "stopped", ["steer"]))
        self.clock.tick(1.0)
        self.assertEqual(self.pair(self.decide(shown_row("waiting", "stopped", BUSY, waiting_since="2026-12-02T10:05:01+00:00"), False)), ("working", "turn"))
        self.clock.tick(1.0)  # two seconds of the mark alone
        row = self.decide(shown_row("waiting", "stopped", BUSY, waiting_since="2026-12-02T10:05:01+00:00"), False)
        self.assertEqual((self.pair(row), row["waiting_why"]), (("waiting", "stopped"), "stopped"))

    def test_a_flip_back_inside_the_window_changes_nothing(self) -> None:
        shown = self.decide(shown_row("working", "", BUSY), True)
        self.clock.tick(0.5)
        self.decide(shown_row("quiet", "", IDLE), True)  # one source says over
        self.clock.tick(0.5)
        back = self.decide(shown_row("working", "", BUSY), True)  # and it was not
        self.assertEqual((self.pair(back), back["state_v"]), (("working", "turn"), shown["state_v"]))
        self.clock.tick(5)  # the window starts again at the next disagreement, not from the first one
        self.decide(shown_row("working", "", BUSY), True)
        self.clock.tick(0.5)
        held = self.decide(shown_row("quiet", "", IDLE), True)
        self.assertEqual((self.pair(held), held["state_v"]), (("working", "turn"), shown["state_v"]))

    def test_pending_tells_when_a_held_end_is_let_go(self) -> None:
        self.decide(shown_row("working", "", BUSY), True)
        row = shown_row("quiet", "", IDLE)
        self.assertIsNone(self.shown.pending(row))
        self.clock.tick(0.5)
        self.decide(row, True)
        self.assertAlmostEqual(self.shown.pending(row) or 0, tasklife.HOLD_SECONDS, places=1)
        self.clock.tick(0.5)
        self.assertAlmostEqual(self.shown.pending(row) or 0, tasklife.HOLD_SECONDS - 0.5, places=1)

    def test_what_is_not_the_end_of_a_working_turn_is_not_held(self) -> None:
        for later in (shown_row("waiting", "outbox", BUSY), shown_row("waiting", "confirm", {"bound": True, "state": "input"}), shown_row("error", "", {"bound": True, "state": "error"}),
                      shown_row("paused", paused_since=STOP_MARK, chat=IDLE), shown_row("waiting", "stopped", {"bound": False})):
            shown = tasklife.Shown(clock=self.clock, wall=self.clock)
            shown.decide(shown_row("working", "", BUSY), True)
            shown.decide(later, True)
            self.assertNotEqual(later["state"], "working", later["waiting_why"] or later["state"])

    def test_working_since_is_the_start_of_the_stretch_and_a_new_turn_does_not_move_it(self) -> None:
        first = self.decide(shown_row("working", "", BUSY))
        self.assertEqual(first["working_since"], BUSY["started_at"])
        queued = dict(BUSY, started_at="2026-12-02T10:09:00+00:00")  # a queued message: a new turn while the task stays working
        self.clock.tick(5)
        self.assertEqual(self.decide(shown_row("working", "", queued))["working_since"], BUSY["started_at"])
        row = self.decide(shown_row("waiting", "stopped", IDLE))  # after the turn ends the stretch is over
        self.assertEqual(row["working_since"], "")
        self.clock.tick(60)
        again = dict(BUSY, started_at="2026-12-02T11:00:00+00:00")
        self.assertEqual(self.decide(shown_row("working", "", again))["working_since"], "2026-12-02T11:00:00+00:00")

    def test_a_question_answered_mid_turn_does_not_restart_the_clock(self) -> None:
        self.decide(shown_row("working", "", BUSY))
        self.decide(shown_row("waiting", "confirm", dict(BUSY, state="input")))
        self.clock.tick(20)
        self.assertEqual(self.decide(shown_row("working", "", BUSY))["working_since"], BUSY["started_at"])

    def test_a_start_the_board_sent_is_the_clock_until_the_host_tells_a_turn(self) -> None:
        sent = {"what": "go", "since": "2026-12-02T10:04:58+00:00", "late": False}
        self.assertEqual(self.decide(shown_row("working", "", IDLE, starting=sent))["working_since"], sent["since"])
        self.clock.tick(1)
        self.assertEqual(self.decide(shown_row("working", "", BUSY))["working_since"], sent["since"])  # the host's turn begins a moment later: the earlier start stays
        fresh = tasklife.Shown(clock=self.clock, wall=self.clock)
        found = shown_row("working", "", {"bound": False})
        fresh.decide(found, True)
        self.assertTrue(found["working_since"])  # only the log says so: now
        began = found["working_since"]
        later = shown_row("working", "", dict(BUSY, started_at="2026-01-01T00:00:00+00:00"))  # the host then says the turn began long before: its start is the true one
        fresh.decide(later, True)
        self.assertEqual((later["working_since"], began > later["working_since"]), ("2026-01-01T00:00:00+00:00", True))

    def test_the_stop_mark_of_the_running_turn_is_not_answered_by_it(self) -> None:
        busy = dict(BUSY)
        self.assertFalse(tasklife.ended_with_turn(shown_row("waiting", "stopped", busy, waiting_since="2026-12-02T10:04:00+00:00"), busy))  # a mark of the turn before
        self.assertTrue(tasklife.ended_with_turn(shown_row("waiting", "stopped", busy, waiting_since="2026-12-02T10:05:30+00:00"), busy))
        self.assertTrue(tasklife.ended_with_turn(shown_row("waiting", "accept", busy, waiting_since="2026-12-02T10:05:30+00:00"), busy))
        self.assertFalse(tasklife.ended_with_turn(shown_row("waiting", "go-plan", busy, waiting_since="2026-12-02T10:05:30+00:00"), busy))  # an approval is answered by the turn it starts
        self.assertFalse(tasklife.ended_with_turn(shown_row("waiting", "stopped", {"bound": True, "state": "busy"}, waiting_since="2026-12-02T10:05:30+00:00"), {"bound": True, "state": "busy"}))  # no start known: the chat's word wins

    def test_forget_drops_the_tasks_that_are_gone(self) -> None:
        self.decide(shown_row("working", "", BUSY))
        self.shown.forget({"other"})
        self.assertEqual(self.shown.tasks, {})


class StuckStateTests(LifeCase):
    """1.9.2 (U8, S1): `stuck` counts the quiet from the start of the turn, not from the last write to the session log."""

    def setUp(self) -> None:
        super().setUp()
        self.new("job")
        self.hook(payload("UserPromptSubmit", S1, prompt="go"))  # a hook call: the session log exists
        self.data = tasks.read(self.root, f"{BASE}/job")
        self.row = shown_row("working", "", dict(BUSY), task=f"{BASE}/job")

    def age_log(self, seconds: int) -> None:
        from core.logs import session_log_path

        path = session_log_path(self.root, str(self.data.get("surface") or "vscode"), str(self.data.get("session_id") or ""))
        os.utime(path, (time.time() - seconds, time.time() - seconds))

    def started(self, seconds_ago: int) -> None:
        self.row["chat"]["started_at"] = datetime.fromtimestamp(time.time() - seconds_ago, timezone.utc).isoformat()

    def test_a_turn_that_just_began_after_hours_of_quiet_is_not_stuck(self) -> None:
        self.age_log(5000)
        self.started(5)
        self.assertIsNone(tasklife.stuck_of(self.root, self.row, 600))

    def test_a_turn_with_no_sign_for_the_limit_is_stuck_and_its_quiet_counts_from_its_start(self) -> None:
        self.age_log(5000)
        self.started(700)
        found = tasklife.stuck_of(self.root, self.row, 600)
        self.assertIsNotNone(found)
        self.assertTrue(700 <= found[0] <= 703, found)
        self.age_log(10)  # the agent made a call a moment ago
        self.assertIsNone(tasklife.stuck_of(self.root, self.row, 600))
        self.age_log(650)  # a call 650 s ago, in a turn that began 700 s ago: 650 s of quiet
        self.assertTrue(650 <= tasklife.stuck_of(self.root, self.row, 600)[0] <= 653)

    def test_no_stuck_without_a_start_nothing_to_wait_for_and_no_good_reason_for_the_quiet(self) -> None:
        self.age_log(5000)
        self.started(700)
        self.row["chat"].pop("started_at")
        self.assertIsNone(tasklife.stuck_of(self.root, self.row, 600))  # never a guess
        self.started(700)
        for change in ({"waiting_why": "plan"}, {"paused_since": STOP_MARK}, {"starting": {"what": "go", "late": False}}, {"chat": {"bound": True, "state": "idle", "started_at": self.row["chat"]["started_at"]}}):
            self.assertIsNone(tasklife.stuck_of(self.root, dict(self.row, **change), 600), change)
        with mock.patch.object(tasklife, "subagent_running", return_value=True):
            self.assertIsNone(tasklife.stuck_of(self.root, self.row, 600))

    def test_a_turn_younger_than_the_limit_reads_nothing(self) -> None:
        self.age_log(5000)
        self.started(30)
        with mock.patch.object(tasks, "read", side_effect=AssertionError("a file was read")), mock.patch.object(tasklife, "log_age", side_effect=AssertionError("the log was looked at")):
            self.assertIsNone(tasklife.stuck_of(self.root, self.row, 600))
            shown = tasklife.Shown()
            shown.decide(self.row, True, self.root, 600)
        self.assertEqual((self.row["state"], self.row["state_why"]), ("working", "turn"))

    def test_the_quiet_starts_again_when_a_wait_for_the_person_ends(self) -> None:
        """After an Allow on a held call the agent had no way to write to its log: the task is not stuck for the time it waited."""
        self.age_log(5000)
        self.started(700)
        shown = tasklife.Shown()
        waiting = shown_row("waiting", "outbox", dict(self.row["chat"]), task=f"{BASE}/job")
        shown.decide(waiting, True, self.root, 600)
        self.assertEqual(waiting["state"], "waiting")
        shown.decide(self.row, True, self.root, 600)  # the approval is given: the turn goes on
        self.assertEqual((self.row["state"], self.row["state_why"]), ("working", "turn"))
        self.assertIsNone(tasklife.stuck_of(self.root, self.row, 600, True, time.time()))
        self.assertTrue(tasklife.stuck_of(self.root, self.row, 600, True, time.time() - 650))  # 650 s after the wait ended: stuck again

    def test_decide_says_stuck_with_the_quiet_on_the_row(self) -> None:
        self.age_log(5000)
        self.started(700)
        shown = tasklife.Shown()
        shown.decide(self.row, True, self.root, 600)
        self.assertEqual((self.row["state"], self.row["state_why"], self.row["idle_s"] >= 700), ("working", "stuck", True))
        self.assertTrue(self.row["idle_at"])


class MessageTests(unittest.TestCase):
    def test_a_message_is_filled_in(self) -> None:
        self.assertEqual(messages.text("task.upgrade.same", current="轻"), "任务已经是“轻”档。")

    def test_an_unknown_name_comes_back_as_it_is(self) -> None:
        self.assertEqual(messages.text("no.such.message", x=1), "no.such.message")

    def test_a_missing_value_gives_the_raw_text_instead_of_an_error(self) -> None:
        self.assertIn("{current}", messages.text("task.upgrade.same"))

    def test_a_table_that_cannot_be_read_is_empty(self) -> None:
        self.assertEqual(messages.table("xx"), {})

    def test_every_message_the_code_names_is_in_the_table(self) -> None:
        known = messages.table("zh")
        named = set()
        for path in ENGINE.rglob("*.py"):
            source = path.read_text(encoding="utf-8")
            named.update(re.findall(r'(?:messages\.text|say)\(\s*"([a-z0-9_.]+)"', source))
        for path in (ENGINE / "modules" / "task" / "web").glob("*.js"):  # the pages name their messages with t("...")
            named.update(name for name in re.findall(r'\bt\(\s*"([a-z0-9_.]+)"', path.read_text(encoding="utf-8")) if not name.endswith("."))
        self.assertTrue(named)
        self.assertEqual(sorted(name for name in named if name not in known), [])

    def test_every_kind_and_tier_has_a_label_and_a_next_step(self) -> None:
        known = messages.table("zh")
        for kind in (*tasks.KINDS, "none"):
            self.assertIn(f"task.kind.{kind}", known)
        for tier in tasks.TIERS:
            self.assertIn(f"task.tier.{tier}", known)
            self.assertIn(f"task.next.{tier}", known)

    def test_no_message_key_is_written_twice(self) -> None:
        """A key written twice in a table is read as the last one: in 1.6.105 a new text took the place of the subtitle of the Live tab."""
        import collections
        for language in ("en", "zh"):
            pairs = json.loads((ENGINE / "core" / f"messages.{language}.json").read_text(encoding="utf-8"), object_pairs_hook=lambda found: found)
            self.assertEqual([key for key, count in collections.Counter(key for key, _value in pairs).items() if count > 1], [], language)

    def test_no_message_is_left_unused(self) -> None:
        source = "\n".join(path.read_text(encoding="utf-8") for path in [*ENGINE.rglob("*.py"), *(ENGINE / "modules" / "task" / "web").glob("*.js")])
        dynamic = (
            "desk.rw.state.", "desk.rw.brain.", "desk.rw.need.", "desk.rw.md.tag.",  # the task page's head and cards (front-end rework): the key is made from the state, the level, the action, the letter of the tag
            "task.kind.", "task.tier.", "task.next.light", "task.next.medium", "task.next.full", "task.waiting.", "desk.hint.", "desk.wait.", "desk.go.", "desk.via.", "board.filter.", "board.archive.", "board.select.", "board.close.", "desk.tab.", "desk.changes.", "desk.missing.", "stage.requirement", "stage.plan", "stage.developing", "stage.writeback", "stage.byhand", "stage.done", "stage.doing", "stage.guide", "stage.check", "fork.why.",
            "insight.stage.", "insight.part.", "insight.wait.", "insight.finding.", "report.source.", "report.status.", "board.state.", "board.queue.", "board.action.", "autorun.why.", "unit.",
            "gate.git.why.", "promote.hint.", "task.resolve.", "log.count.", "path.what", "delete.what", "approval.person_only", "event.", "mdreport.promote.", "doctor.language.source.", "doctor.override.how.", "doctor.target.kind.", "doctor.output.sample", "kbstatus.next.", "rules.reply.", "rules.ask.reply.", "board.vs.why.", "desk.chat.", "desk.send.lang.", "send.refused.", "ask.refused.answer.", "create.refused.", "fileop.refused.", "openfolder.refused.", "board.new.perm.", "report.gate.v.", "board.warn.", "desk.trace.", "compact.refused.",
            "dock.kb.", "dock.co.company", "dock.co.tools", "dock.co.standards", "dock.co.instructions.one", "dock.co.reads", "dock.co.writes", "dock.co.execs", "dock.co.destroys", "dock.co.miss.", "dock.co.file.", "board.enter.tool.", "dock.group.", "dock.step.", "dock.atlas.mode.", "connections.layer.", "connections.step.", "board.enter.g.", "board.enter.n.", "setup.kb.none", "board.setup.", "stage.partial", "stage.failed", "desk.group.", "desk.jump.", "desk.ctx.part.", "desk.ctx.group.", "desk.ctx.level.", "desk.faces.kind.", "desk.rewind.why.", "desk.fact.", "board.wall.state.", "board.enter.t.", "board.enter.d.", "board.enter.m.", "connections.state.", "connections.tip.", "board.enter.tip.", "board.enter.say.", "board.enter.sys.col.", "machine.conn.src.", "desk.outbox.verb.", "desk.outbox.fact.", "board.enter.sys.state.", "outbox.draft.", "outbox.state.", "outbox.reason.", "wait.approval.follow.", "desk.outbox.reason.", "desk.outbox.agent.", "desk.evidence.out.", "ready.files", "ready.kb.domains", "ready.kb.skills", "ready.packs", "ready.repos", "ready.vs.", "board.enter.cs.", "board.vs.restart.why.", "ui.brain.ctx.", "ui.brain.line.", "ui.brain.max.", "ui.brain.why.",
            "ready.p.broken.short", "ready.p.unreadable.short", "ready.p.identity.", "gate.external.outbox.what", "gate.external.autorun.what",  # 1.7.38 (F1): the key is built from a base and a suffix (`.short`, `.one`, `.what`, `.unknown`)
            "desk.stmt.zone.",  # 1.7.38 (F3): the zone of a statement is the end of the key (read, write, ask, refuse; and `.tip`)
            "gate.external.unpinned.why.", "gate.external.hidden.", "gate.external.invalid", "gate.policy.unreadable.note",  # 1.7.38 (F2): the end of the key is the state of the call (`rules.py`, `external.py`, `failclosed.py`), or the key is written between single quotes inside an f-string (`fallback.py`)
            "desk.autorun.warn.", "desk.autorun.result.",  # 1.8.0: autorun.js builds the key from a warning code or a step result (the Start form and its fields are gone: F47)
            "desk.sa.ar.", "desk.sa.leg.", "desk.sa.run.seg.", "desk.sa.run.state.",  # Subagents (front-end rework, F42): subagents.js and autorun.js build the key from a pick's name, a legend's, a step's state
            "desk.live.job.",  # live.js and board.js build the key from the state of a watched job (run, failed, lost, unsure, done, off) or the fact a line of its card shows
            "guard.why.",  # hook extension: the task page builds the key from `chat.guard.why` (off, policy, missing, changed) that the link gives
            "ready.act.", "ready.r.copilot.",  # 1.8.x: the button and the problems of the board's own agent host are built from the line's `why` (ready.py)
            "board.ask.auth.reason.",  # 1.8.x B5: chat.js builds the key from why a tool waits for a sign-in (required, expired, insufficientScope)
            "acct.plan.", "acct.sw.", "menu.copilot.",  # 1.8.38, 1.8.39 (topmenu.js: the state of the Copilot check): acct.js builds the key from the plan and the switch's name (copilotacct.SWITCHES)
            "desk.calls.filter.", "desk.calls.why.", "desk.calls.outcome.", "desk.calls.verb.", "desk.scripts.last.",  # callrows.js builds the key from a filter, why no output was kept, how a call ended, its verb
            "desk.gate.pill.", "desk.gate.all", "desk.gate.refused", "desk.gate.card", "desk.gate.model", "desk.gate.end.", "desk.checks.not.", "desk.checks.note.", "desk.checks.good", "desk.checks.again", "desk.checks.bad", "desk.checks.old", "desk.checks.skip", "desk.checks.ist", "desk.checks.unknown",  # gatelist.js and checks.js build the key from a filter, how a call ended, a state of a check, why a PASS is not proven, a note about TEST.md
            "super.day.act.",  # 1.9.2 (U15): superday.js builds the key from the action's name (spaces as hyphens); an unknown name is `super.day.act.other`
            "br.num.p.", "br.num.top.",  # 1.9.2 (U6): board.js builds the key of the window from the period (today, week, month, open)
            "wizard.c.way.by.", "wizard.c.way.why.",  # 1.9.22: wizard.js builds the key from where the proxy was found and from why the way to GitHub is closed (core/netway.py)
            "update.why.",  # self-update: ready.py builds the key from the failure code of the upgrade (network, timeout, git, badzip, version, write, mixed, busy)
            "waits.what.",  # 1.8.5: common.js startingTip builds the key from what the board sent (`starting.what`)
            "drives.word.", "drives.why.", "drives.now.", "drives.cut.",  # Windows server pack: boardserve and servers.js build the key from how connecting a network drive ended (core/winnet.word)
            "waits.step.",  # 1.9.5 (start steps B): common.js stepsNode builds the short label from the step's name
            "desk.faces.go.",  # W9-12: common.js goWords builds the key from the kind of a go-on message the board sent (req, plan, promote, recover, review)
            "waits.intent.",  # 1.9.x step 51: intent.js builds the key from the in-progress word of the action table (actions.js `TABLE`: pausing, resuming ...)
            "waits.decide.word.",  # 1.9.2 (N5): intent.js builds the key from the page's name of a held act (`accept`, `approve`, `close`, `review-extend` ...) or the variant a mark says (`deny`)
            "desk.set.open.why.",  # 1.8.51: desk.js builds the key from `systems.may_open`'s word (read-only, locked, no)
            "desk.outbox.told.", "desk.outbox.tell.why.",  # 1.8.55: desk.js builds the key from how the agent heard an approval (wait, steer, message); boardserve.tell_refusal from why the board could not tell it
            "desk.accept.pushed.tip.", "super.why.accept.",  # 1.9.4: desk.js and common.js build the key from where a promoted task's work is (pushed, committed, failed, secret)
            "br.group.", "br.sort.", "br.needs.", "br.all.",
            # companytab.js builds these `dock.co.` keys: `head(key)`, `kinds(rows, key)`, `"dock.co.tools." + group`, `"dock.co.miss." + code`, `"dock.co.file." + state`, `"dock.co." + row.kind + ".one"`
            "dock.sk.place.", "dock.sk.when.", "dock.sk.path.", "dock.sk.keeper.", "dock.sk.by.", "dock.sk.card.",  # 2.0: companytab.js builds the key of a place of the Skills tab, and of a line of a skill's card, from the place's key, the owner or the attribute
            "unattended.line.",  # the gate builds the key from why the reader of a terminal line refused it
            "events.ui.tip.", "events.ui.src.", "events.ui.choice.", "events.ui.note.label.", "events.ui.start.tip", "events.ui.dismiss.tip",  # eventpage.py builds the key from a line's label, a source's dot, Super's choice, a note's kind and a button
            "events.run.delivered.", "events.run.waits.", "events.run.limit.", "events.ui.jobs.", "events.switch.conns.",  # the .one and .none forms of a count (core.readyitems.count)
            "flows.none.", "flows.report.", "flows.result.", "flows.ui.s.", "flows.ui.n.", "flows.ui.day.", "flows.ui.open", "flows.ui.loose", "flows.ui.unseen", "flows.ui.jobs.one",  # flowreport.py and flowpage.py build the key from why a failure has no cause, a part of the report, a result, how a job stands, a count, how a morning went
            "events.why.", "events.out.", "events.gate.",  # events: eventbox.py builds the key from why a row is held, from what became of it, and from why the gate did not run a source's query
            "ui.form.kind.",  # front-end rework (forms): chat.js builds the short word of a kind chip from the kind  # front-end rework: board.js builds the group tip, the sort word and the Needs you / All tips from a key
            "report.cause.", "report.makeup.", "report.owner.", "report.part.tip.",  # report rebuild: the Credits card builds the key from the cause, the part of the input side, its owner; the time card from the part of the time
            "report.perf.owner.","report.perf.confidence.", "report.perf.metric.", "report.perf.origin.", "report.perf.why.", "report.perf.chain.", "report.perf.priority.", "report.perf.outcome.", "report.perf.fact.",  # 1.7.41: the review page builds the key from an owner, an origin, a fact and so on (perfpage.js)
        )
        source = source.replace('messages.text(\n            "', 'messages.text("')
        unused = [name for name in messages.table("zh") if f'"{name}"' not in source and not name.startswith(dynamic)]
        self.assertEqual(unused, [])


if __name__ == "__main__":
    unittest.main()

