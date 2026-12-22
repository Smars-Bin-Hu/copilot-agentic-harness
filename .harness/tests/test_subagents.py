"""The Subagents switches of a task and its one Credits limit (parallel-subagents goal, DESIGN section 7): set and status by the command line and by the board, the refusals of a value,
the limit (the spend of the main agent and of every subagent, a worker, a reviewer and a mapper call refused at it, the line in the agent's context), and autorun, which asks no spend limit of its own now.

The usage rows are the one of a real Copilot CLI run (`test_autorun_hooks.USAGE_ROW`, from `events-dae9f189.jsonl`), given a price (`priced`): an API key run records none."""

from __future__ import annotations

import argparse
import json
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest import mock

import support  # noqa: F401  (puts the engine on sys.path)
import test_autorun_hooks as hooks
import test_autorun_board
import test_boardacts
from support import pre_tool
from taskcase import NAME, SESSION, TASK
from test_autorun import TODO
from test_autorun_hooks import AGENTS
from test_vslink import until
from test_autorun_spend import Home

from core import copilot_events, messages
from core.autorunfiles import state_dir
from core.paths import cli_command
from modules.task import autorun, boardserve, commands, common, subagents, task as task_ops, taskagents
from modules.task.common import CommandError

READER = {"agent_type": "reviewer", "prompt": "check the result"}
MAPPER = {"agent_type": "mapper", "prompt": "read part 1"}


class SubCase(hooks.HookCase):
    """A task with a plan, steps and checks on, its session's events file, and the helpers to set the switches and to add usage."""

    def setUp(self) -> None:
        super().setUp()
        self.home = Home(self, SESSION)
        self.env = dict(self.env, **{"COPILOT_HOME": str(self.home.folder)})  # a hook runs in its own process: it reads the same Copilot home

    def spend(self, main: float = 0.0, sub: float = 0.0) -> None:
        """Usage rows into the events file: the main agent's, and a subagent's (a row with an `agentId`)."""
        text = (hooks.priced(main) if main else "") + (hooks.priced(sub, AGENTS[0]) if sub else "")
        self.home.add(text)

    def set(self, **given: Any) -> Dict[str, Any]:
        return subagents.set_by_person(self.root, NAME, interactive=True, **given)

    def status(self) -> Dict[str, Any]:
        return subagents.status(self.root, NAME)["subagents"]

    def refusal_of(self, output: Dict[str, Any]) -> str:
        self.assertEqual(self.decision(output), "deny", output)
        return self.reason(output)


class SetStatusTests(SubCase):
    def test_set_and_status_by_the_command_line(self) -> None:
        self.prepare()
        parser = argparse.ArgumentParser()
        commands.register_task(parser.add_subparsers(dest="top"))
        with mock.patch.object(commands, "repo_root", return_value=self.root), mock.patch("core.approval.terminal_person", return_value=True):
            args = parser.parse_args(["task", "subagents", "set", "--task", NAME, "--review", "2", "--workers", "2", "--credits", "100"])
            result = args.handler(args)
            self.assertEqual({key: result["subagents"][key] for key in ("review", "workers", "credits", "reached")}, {"review": 2, "workers": 2, "credits": 100, "reached": False})
            args = parser.parse_args(["task", "subagents", "set", "--task", NAME, "--workers", "3"])  # a field left out stays
            self.assertEqual({key: args.handler(args)["subagents"][key] for key in ("review", "workers", "credits")}, {"review": 2, "workers": 3, "credits": 100})
            args = parser.parse_args(["task", "subagents", "set", "--task", NAME, "--credits", "none"])
            self.assertEqual({key: args.handler(args)["subagents"][key] for key in ("workers", "credits")}, {"workers": 3, "credits": None})
        found = self.run_cli("task", "subagents", "status")["subagents"]  # the command itself, as the agent runs it (its own process has no Copilot home of this test: the spend is not known there)
        self.assertEqual({key: found[key] for key in ("review", "workers", "autorun", "credits", "reached", "running")}, {"review": 2, "workers": 3, "autorun": "off", "credits": None, "reached": False, "running": []})
        self.assertEqual((self.status()["spent"], self.status()["spent_known"]), (0.0, True))
        self.assertEqual(self.data()["review"]["n"], 2, "the checks are the task's own `review.n`")

    def test_the_agent_cannot_set_them(self) -> None:
        self.prepare()
        self.assertIn("不由 agent 运行", self.refused("task", "subagents", "set", "--workers", "2"))
        self.assertNotIn("subagents", self.data())
        self.assertEqual(self.run_cli("task", "subagents", "status")["subagents"]["workers"], 1, "a task never set: off, no limit")

    def test_a_value_out_of_range_is_refused_and_nothing_changes(self) -> None:
        self.prepare()
        self.set(workers=2, credits=50)
        top = subagents.settings(self.root)["max_workers"]
        for bad in ({"workers": top + 1}, {"workers": -1}, {"workers": True}, {"review": 9}, {"review": -1}, {"credits": -1}, {"credits": 0}, {"credits": "many"}, {"credits": True}, {"credits": 1.5}):
            with self.assertRaises(CommandError, msg=bad):
                self.set(**bad)
        with self.assertRaises(CommandError):
            self.set(workers=2, review=9)  # one bad value stops the whole call
        found = self.status()
        self.assertEqual((found["workers"], found["credits"], found["review"]), (2, 50, 1), "[review]=1 came from the prompt of `prepare`")
        self.assertEqual(self.set(workers=0)["subagents"]["workers"], 1, "0 is taken as off")

    def test_a_typed_limit_is_taken_whole_or_refused_never_cleaned_up(self) -> None:
        # W4-01: the page dropped non-digits ("1.5" was stored as 15, "1e3" as 13, "-5" as 5, "0" as no limit). The command line and the page both refuse, with the reason
        self.prepare()
        self.set(credits=50)
        for typed in ("1.5", "1e3", "-5", "0", "00", "15 credits", "\u00b2", "\u0663", "9" * 5000, "1,000"):
            with self.assertRaises(CommandError, msg=typed) as caught:
                self.set(credits=typed)
            self.assertIn(subagents.say("subagents.set.credits", high=subagents.MAX_CREDITS), str(caught.exception))
        self.assertEqual(self.status()["credits"], 50, "nothing was stored")
        self.assertEqual(self.set(credits=" 15 ")["subagents"]["credits"], 15)
        import shutil
        import subprocess
        if not shutil.which("node"):
            self.skipTest("node is not installed: the page's check is not run")
        page = (Path(subagents.__file__).parent / "web" / "subagents.js").read_text(encoding="utf-8")
        piece = "\n".join(line for line in page.splitlines() if line.strip().startswith(("const LIMIT_MAX =", "const limitOk =")))
        self.assertNotIn("replace(/[^0-9]/g", page, "the field never strips what was typed")
        self.assertNotIn("maxlength: 9", page, "a pasted number is never cut")
        samples = ["", "1", "15", "1000000000", "1.5", "1e3", "-5", "0", "007", "1000000001", "12a", "\u00b2"]
        out = subprocess.run(["node", "-e", piece + "\nconsole.log(JSON.stringify(" + json.dumps(samples) + ".map(limitOk)));"], capture_output=True, text=True, check=True).stdout
        self.assertEqual(dict(zip(samples, json.loads(out))), {"": True, "1": True, "15": True, "1000000000": True, "1.5": False, "1e3": False, "-5": False, "0": False, "007": True,
                                                              "1000000001": False, "12a": False, "\u00b2": False})
        self.assertIn("LIMIT_MAX = 1000000000;", page)
        self.assertEqual(subagents.MAX_CREDITS, 1000000000, "the page's top is the server's")

    def test_a_closed_task_is_refused(self) -> None:
        self.prepare()
        self.run_cli("task", "close", "--todo-open", "test")
        with self.assertRaises(CommandError):
            self.set(workers=2)

    def test_the_spend_is_the_tasks_own_from_its_start_and_a_new_limit_does_not_reset_it(self) -> None:
        """1.9.2 (F9): the window said "0 used" on a task that had spent 39, because counting began at the first set."""
        self.prepare()
        self.spend(main=5.0)  # before the first set: the task's own, and counted
        self.assertAlmostEqual(self.status()["spent"], 5.0, msg="a task never set shows what it spent")
        self.set(credits=100)
        self.spend(main=2.0, sub=3.0)
        self.assertAlmostEqual(self.status()["spent"], 10.0)
        self.set(credits=50)
        self.assertAlmostEqual(self.status()["spent"], 10.0)

    def test_the_limit_is_compared_with_the_spend_from_the_start(self) -> None:
        self.prepare()
        self.spend(main=39.0)
        done = self.set(credits=20)
        self.assertEqual((done["subagents"]["spent"], done["subagents"]["reached"]), (39.0, True), "a limit under what the task already spent is reached at once")

    def test_what_a_checkpoint_adds_on_top_of_the_calls_is_counted_as_the_head_counts_it(self) -> None:
        self.prepare()
        self.spend(main=4.0)
        self.home.add(json.dumps({"type": "session.usage_checkpoint", "timestamp": "2026-01-01T00:00:00Z", "data": {"totalNanoAiu": int(6.5e9)}}) + "\n")
        self.assertAlmostEqual(self.status()["spent"], 6.5, msg="4 in calls, 2.5 the compaction's summing-up")
        self.spend(main=1.0)
        self.assertAlmostEqual(self.status()["spent"], 7.5)

    def test_the_earlier_sessions_of_the_task_count_too(self) -> None:
        self.prepare()
        self.home.add(hooks.priced(7.0), "s-earlier")
        with task_ops.locked(self.root, TASK) as data:
            data["sessions"] = [{"session_id": "s-earlier"}, {"session_id": SESSION}]
        self.spend(main=2.0)
        self.assertAlmostEqual(self.status()["spent"], 9.0)

    def test_an_older_count_is_made_again_from_the_start(self) -> None:
        self.prepare()
        self.spend(main=6.0)
        self.set(credits=100)
        with task_ops.locked(self.root, TASK) as data:  # what 1.9.1 stored: counting began at the first set (nothing counted), no `whole`
            data["subagents"]["cost"] = {"session": SESSION, "pos": self.home.path().stat().st_size, "nano": 0}
        self.assertAlmostEqual(self.status()["spent"], 6.0)

    def test_a_row_reads_no_file_and_says_nothing_for_a_task_that_has_no_count(self) -> None:
        self.prepare()
        self.spend(main=3.0)
        self.assertIsNone(subagents.row_of(self.data(), self.root, TASK)["spent"], "the page then uses the head's number")
        self.set(credits=100)  # the set counts from the start, and the row shows that count (the hook keeps it forward)
        self.assertEqual(subagents.row_of(self.data(), self.root, TASK)["spent"], 3.0)
        self.spend(main=1.0)
        self.status()  # a read saves nothing
        self.assertEqual(subagents.row_of(self.data(), self.root, TASK)["spent"], 3.0)


class BoardTests(test_boardacts.ActsCase):
    def setUp(self) -> None:
        super().setUp()
        self.home = Home(self, SESSION)

    def test_a_call_without_a_cid_answers_with_the_status(self) -> None:
        status, data, _ = self.post("/api/subagents", {"task": TASK, "workers": 2, "review": 1, "credits": 100})
        self.assertEqual(status, 200, data)
        found = data["result"]["subagents"]
        self.assertEqual({key: found[key] for key in ("review", "workers", "credits", "spent_known", "reached")}, {"review": 1, "workers": 2, "credits": 100, "spent_known": True, "reached": False})
        self.assertEqual(self.data()["subagents"]["by"], "board")
        status, data, _ = self.post("/api/subagents", {"task": TASK, "credits": None})  # null is no limit; workers stays
        self.assertEqual((status, data["result"]["subagents"]["credits"], data["result"]["subagents"]["workers"]), (200, None, 2))

    def test_a_call_with_a_cid_is_accepted_and_ends_by_an_event(self) -> None:
        status, data, _ = self.post("/api/subagents", {"task": TASK, "workers": 3, "cid": test_boardacts.CID})
        self.assertEqual((status, data.get("accepted"), data.get("cid")), (200, True, test_boardacts.CID))
        line = self.outcome()
        self.assertEqual((line["state"], line["result"]["subagents"]["workers"]), ("done", 3))
        taken = [item for item in self.told if item.get("cid") == test_boardacts.CID][0]
        self.assertEqual((taken["state"], taken["task"], taken["action"], taken["class"]), ("accepted", TASK, "subagents", 2))
        self.assertIn(test_boardacts.CID, self.boards[0].acts.cids_of(boardserve.Board.row_name(TASK)), "the task's row carries the cid")

    def test_a_refusal_comes_back_as_409_and_as_a_failed_event(self) -> None:
        for body in ({"workers": 4}, {"review": 9}, {"credits": -1}):
            status, data, _ = self.post("/api/subagents", dict(body, task=TASK))
            self.assertEqual(status, 409, body)
            self.assertTrue(data["error"], body)
        status, data, _ = self.post("/api/subagents", {"task": TASK, "workers": 2, "autorun": "yes"})
        self.assertEqual(status, 409)
        self.assertEqual(data["error"], subagents.say("subagents.set.autorun"))
        self.assertNotIn("subagents", self.data(), "a refused call changes nothing")
        self.post("/api/subagents", {"task": TASK, "workers": 4, "cid": test_boardacts.CID})
        line = self.outcome()
        self.assertEqual(line["state"], "failed")
        self.assertTrue(line["why"])

    def test_a_closed_task_is_refused(self) -> None:
        self.run_cli("task", "close", "--todo-open", "test")
        self.assertEqual(self.post("/api/subagents", {"task": TASK, "workers": 2})[0], 409)

    def test_the_page_must_be_paired(self) -> None:
        self.assertEqual(self.request("POST", "/api/subagents", {"task": TASK, "workers": 2})[0], 403)
        self.assertEqual(self.request("GET", "/api/subagents?task=" + NAME)[0], 403)

    def test_the_read_gives_steps_calls_and_the_status(self) -> None:
        (self.task / "TODO.md").write_text("# TODO\n\n- [x] one\n- [ ] two\n- [?] three\n", encoding="utf-8")
        self.post("/api/subagents", {"task": TASK, "workers": 2, "credits": 20})
        status, data, _ = self.request("GET", "/api/subagents?task=" + NAME, cookie=self.pair())
        self.assertEqual(status, 200, data)
        self.assertEqual([(step["n"], step["text"], step["done"], step["parked"], step["running_call"]) for step in data["steps"]], [(1, "one", True, False, None), (2, "two", False, False, None), (3, "three", False, True, None)])
        self.assertEqual(data["calls"], [])
        self.assertEqual((data["status"]["workers"], data["status"]["credits"]), (2, 20))

    def test_the_read_gives_the_checkpoints_and_which_step_has_one(self) -> None:
        (self.task / "TODO.md").write_text("# TODO\n\n- [x] one [check]\n- [ ] two\n- [ ] three\n", encoding="utf-8")
        cookie = self.pair()
        status, data, _ = self.request("GET", "/api/subagents?task=" + NAME, cookie=cookie)
        self.assertEqual(status, 200, data)
        self.assertEqual([(step["n"], step["check"]) for step in data["steps"]], [(1, True), (2, False), (3, True)])
        self.assertEqual(data["checkpoints"], [
            {"after": 1, "kind": "self", "n": 1, "used": 0, "checks_max": 3, "passes": 0, "verdict": "open"},
            {"after": 3, "kind": "self", "n": 1, "used": 0, "checks_max": 3, "passes": 0, "verdict": "todo"},
        ], "the checks are off: self-checks, n 1, at most 3")
        self.post("/api/subagents", {"task": TASK, "review": 2})
        data = self.request("GET", "/api/subagents?task=" + NAME, cookie=cookie)[1]
        self.assertEqual([(item["kind"], item["n"], item["checks_max"]) for item in data["checkpoints"]], [("review", 2, 4), ("review", 2, 4)])
        self.assertEqual(set(data["checkpoints"][0]), {"after", "kind", "n", "used", "checks_max", "passes", "verdict"})

    def test_the_read_after_real_rounds_shows_the_checks_used_and_the_pass(self) -> None:
        """The checkpoints are read from the rounds the task really has (`task review start`, a reviewer's verdict): one failed and one passed round of the first checkpoint are `used` 2 and its verdict `pass`."""
        from modules.task import taskreview

        (self.task / "TODO.md").write_text("# TODO\n\n- [x] one [check]\n- [x] two\n", encoding="utf-8")
        self.dev("notes.md", "v1\n")
        self.post("/api/subagents", {"task": TASK, "review": 1})
        cookie = self.pair()
        before = self.request("GET", "/api/subagents?task=" + NAME, cookie=cookie)[1]
        self.assertEqual([(item["used"], item["verdict"]) for item in before["checkpoints"]], [(0, "open"), (0, "todo")])
        self.run_cli("task", "review", "start", "--checkpoint", "1")  # without a run of autorun a stage is checked when it is named
        taskreview.record(self.root, TASK, "VERDICT: FAIL\n- DEV/notes.md:1 the rows are wrong | basis: REQ.md\n")
        self.dev("notes.md", "v2\n")  # the same work is not checked twice
        self.run_cli("task", "review", "start", "--checkpoint", "1")  # without a run of autorun a stage is checked when it is named
        taskreview.record(self.root, TASK, "VERDICT: PASS\n")
        status, data, _ = self.request("GET", "/api/subagents?task=" + NAME, cookie=cookie)
        self.assertEqual(status, 200, data)
        first, last = data["checkpoints"]
        self.assertEqual((first["after"], first["kind"], first["verdict"], first["passes"]), (1, "review", "pass", 1))
        self.assertGreater(first["used"], 0)
        self.assertEqual(first["used"], 2, "both rounds were used")
        self.assertEqual((last["used"], last["verdict"]), (0, "open"), "the checkpoint after step 2 is next")
        self.assertEqual(subagents.view(self.root, TASK)["checkpoints"], data["checkpoints"], "the page and the function read the same")

    def test_the_row_of_the_board_carries_the_status(self) -> None:
        self.post("/api/subagents", {"task": TASK, "workers": 2, "credits": 20})
        from modules.task import taskagents

        found = taskagents.of(self.root, TASK, self.data())["subagents"]
        self.assertEqual({key: found[key] for key in ("workers", "credits", "reached")}, {"workers": 2, "credits": 20, "reached": False})
        self.assertNotIn("running", found)


class AutorunSwitchTests(test_autorun_board.BoardCase):
    """`POST /api/subagents` with `autorun` (AUTORUN-API section 2): the board with a bound chat, a task ready for autorun and a paired browser."""

    def approve_plan(self) -> str:
        """The board's own thread (`statehub`) writes the task's report page once, a moment after the board starts. A routed run (`test_hookequiv`) puts the whole root back after each hook call of `setUp`: a page written during that
        is a "File exists" in the copy. So the page is waited for here, before the first hook call (`prompt` follows this in `BoardCase.setUp`)."""
        code = super().approve_plan()
        page = common.task_report_file(self.root, NAME, common.REPORT_HTML)
        self.assertTrue(until(page.is_file), f"the board did not write {page}")
        return code

    def ask(self, **fields: Any) -> Any:
        return self.post("/api/subagents", {"task": TASK, **fields})

    def test_autorun_true_with_the_three_picks_switches_it_on_without_a_code(self) -> None:
        status, data, _ = self.ask(autorun=True, main_model="claude-haiku-5.5", worker_model="claude-sonnet-5.5", compact_percent=70)
        self.assertEqual(status, 200, data)
        found = data["result"]["subagents"]
        self.assertEqual((found["autorun"], found["picks"]), ("on", {"main_model": "claude-haiku-5.5", "worker_model": "claude-sonnet-5.5", "compact_percent": 70, "cost_optimization": True}))
        self.assertEqual(self.data()["autorun"]["state"], "on")
        self.assertTrue(until(lambda: [item for item in self.sends() if item["message"]["text"] == "/compact"]))  # the Start order, as `/api/autorun/on` gives it

    def test_autorun_true_in_mode_me_names_every_missing_pick_and_changes_nothing(self) -> None:
        self.models_me()
        status, data, _ = self.ask(autorun=True, workers=2, credits=40, main_model="claude-haiku-5.5")
        self.assertEqual(status, 409)
        self.assertEqual(data["error"], autorun.say("subagents.deny.picks", missing="worker_model, compact_percent"))
        self.assertFalse(self.data().get("autorun"))
        self.assertNotIn("subagents", self.data(), "the picks are looked at before the switches are set")
        status, data, _ = self.ask(autorun=True)
        self.assertEqual(data["error"], autorun.say("subagents.deny.picks", missing="main_model, worker_model, compact_percent"))
        status, data, _ = self.ask(autorun=True, main_model="claude-haiku-5.5", worker_model="claude-sonnet-5.5", compact_percent=70)
        self.assertEqual((status, data["result"]["subagents"]["autorun"]), (200, "on"))

    def test_autorun_true_with_cost_optimization_on_stores_auto_and_review_0_is_fine(self) -> None:
        self.assertEqual(self.data()["review"]["n"], 1)
        status, data, _ = self.ask(autorun=True, review=0, workers=2, credits=40)
        self.assertEqual(status, 200, data)
        found = data["result"]["subagents"]
        self.assertEqual((found["autorun"], found["review"], found["workers"], found["credits"]), ("on", 0, 2, 40))
        self.assertEqual(found["picks"], {"main_model": "auto", "worker_model": "auto", "compact_percent": "auto", "cost_optimization": True})

    def test_a_pick_the_host_does_not_list_or_a_percent_out_of_range_is_refused(self) -> None:
        for bad in ({"main_model": "gpt-6-luna"}, {"main_model": "nothing-like-it"}, {"worker_model": "not-listed"}, {"compact_percent": 0}, {"compact_percent": 96}):
            self.assertEqual(self.ask(autorun=True, **bad)[0], 409, bad)
        self.assertFalse(self.data().get("autorun"))

    def test_autorun_false_is_the_stop_of_the_run_card(self) -> None:
        self.assertEqual(self.ask(autorun=True)[0], 200)
        status, data, _ = self.ask(autorun=False)
        self.assertEqual(status, 200, data)
        self.assertEqual(data["result"]["subagents"]["autorun"], "off")
        run = self.data()["autorun"]
        self.assertEqual((run["state"], run["stopped"]["why"]), ("off", "person"))
        self.assertEqual(self.ask(autorun=False)[0], 409, "it is off already, as `/api/autorun/stop` says")

    def test_without_the_field_autorun_is_left_as_it_is_and_a_text_is_refused(self) -> None:
        self.assertEqual(self.ask(autorun=True)[0], 200)
        status, data, _ = self.ask(workers=2)
        self.assertEqual((status, data["result"]["subagents"]["autorun"]), (200, "on"))
        self.assertEqual(self.ask(autorun="yes")[0], 409)
        self.assertEqual(self.ask(autorun=1)[0], 409)


class LimitTests(SubCase):
    def test_the_spend_is_every_usage_row_of_the_session_main_and_subagent(self) -> None:
        self.prepare()
        self.set(credits=10)
        self.spend(main=3.0, sub=4.0)
        found = self.status()
        self.assertEqual((found["spent"], found["spent_known"], found["reached"]), (7.0, True, False))
        self.spend(main=3.0)
        self.assertTrue(self.status()["reached"])
        self.assertTrue(copilot_events.call_nano(json.loads(hooks.priced(1.0))["data"]), "the rows are priced")

    def test_a_worker_call_is_refused_at_the_limit_with_the_spend_and_the_limit(self) -> None:
        self.prepare()
        self.on()
        self.set(credits=10)
        self.spend(main=4.0)
        self.assertEqual(self.call(model="m"), {}, "under the limit the call goes on")
        self.end()
        self.spend(sub=6.0)
        out = self.call(model="m")
        text = self.refusal_of(out)
        self.assertEqual(text, subagents.say("subagents.deny.limit", spent="10", limit=10, command=cli_command()))
        self.assertEqual(len([row for row in self.ledger() if row["event"] == "start"]), 1, "the refused call opened no line")
        self.assertTrue(self.data()["subagents"]["reached"])
        row = [item for item in self.session_log(SESSION) if item.get("tool_name") == "Agent"][-1]
        self.assertEqual(row["kind"], "task-subagent")

    def test_a_reviewer_call_and_a_mapper_call_are_refused_at_the_limit_too(self) -> None:
        self.prepare()
        self.set(credits=5)
        refusal = subagents.say("subagents.deny.limit", spent="5", limit=5, command=cli_command())
        for given in (READER, MAPPER):
            below = self.hook(pre_tool(SESSION, "Agent", given))
            self.assertNotEqual(self.reason(below) if self.decision(below) else "", refusal, given)  # under the limit the call meets its own rules (a mapper is refused while Parallel subagents is off), not the limit
        self.spend(main=5.0)
        for given in (READER, MAPPER):
            self.assertEqual(self.refusal_of(self.hook(pre_tool(SESSION, "Agent", given))), refusal, given)

    def test_the_context_says_so_while_the_limit_is_reached_and_the_person_still_gets_through(self) -> None:
        self.prepare()
        self.set(credits=5)
        line = subagents.say("subagents.limit.reached", spent="6", limit=5, command=cli_command())
        self.assertNotIn(line, self.context(self.prompt("go on")))
        self.spend(main=6.0)
        loud = self.prompt("go on")
        self.assertNotIn("permissionDecision", loud, "the person's own message is not blocked")
        self.assertIn(line, self.context(loud))
        self.set(credits=100)  # raised: the line goes
        self.assertNotIn(line, self.context(self.prompt("go on")))
        self.assertFalse(self.status()["reached"])

    def test_a_null_limit_never_refuses_and_reads_nothing(self) -> None:
        self.prepare()
        self.on()
        self.set(workers=2)
        self.spend(main=1000.0)
        self.assertEqual(self.call(model="m"), {})
        self.assertNotIn(subagents.say("subagents.limit.reached", spent="1000", limit=1, command=cli_command())[:10], self.context(self.prompt("go on")))
        self.assertEqual(self.data()["subagents"]["cost"]["pos"], 0, "no limit: the hooks did not read the events")

    def test_an_unreadable_record_never_refuses_and_status_says_the_spend_is_not_known(self) -> None:
        self.prepare()
        self.on()
        self.set(credits=1)
        self.spend(main=9.0)
        self.home.path().unlink()
        self.assertEqual(self.call(model="m"), {})
        found = self.status()
        self.assertEqual((found["spent"], found["spent_known"], found["reached"]), (None, False, False))
        self.assertTrue(subagents.status(self.root, NAME)["notes"])

    def test_an_events_file_that_is_shorter_than_where_counting_ended_is_read_from_its_start(self) -> None:
        self.prepare()
        self.set(credits=100)
        self.spend(main=4.0, sub=4.0)
        self.prompt("go on")  # a hook reads and keeps the count
        self.assertEqual(self.status()["spent"], 8.0)
        self.home.path().write_text("", encoding="utf-8")  # a new file: the position is past its end
        self.spend(main=1.0)
        self.assertEqual(self.status()["spent"], 9.0, "what was counted stays, the new rows add")


class AutorunTests(SubCase):
    def test_autorun_on_asks_no_spend_limit_and_no_code(self) -> None:
        self.prepare()
        self.set(credits=300)
        with mock.patch("builtins.input", side_effect=AssertionError("something was asked")), mock.patch("core.approval.ask", side_effect=AssertionError("a code was asked")):
            result = autorun.turn_on(self.root, NAME, interactive=True, force=True, options={})
        self.assertNotIn("budget", result)
        self.assertEqual(result["credits"], 300)
        self.assertIsNone(json.loads((state_dir(self.root, TASK) / autorun.CONFIG_FILE).read_text(encoding="utf-8"))["budget"])

    def test_the_status_carries_the_run_word_and_the_picks(self) -> None:
        self.prepare()
        found = self.status()
        self.assertEqual((found["autorun"], found["picks"]["main_model"], found["picks"]["cost_optimization"]), ("off", None, True))
        self.assertIsNone(found["picked"], "never ran: not known")
        self.on(options={"manager_model": {"id": "m-big"}, "worker": {"default": "m-mid"}, "compact_percent": 50})
        found = self.status()
        self.assertEqual((found["autorun"], found["picks"]), ("on", {"main_model": "m-big", "worker_model": "m-mid", "compact_percent": 50, "cost_optimization": True}))
        row = taskagents.of(self.root, TASK, self.data())["subagents"]  # the row of the board has the same two fields, read from the run state
        self.assertEqual((row["autorun"], row["picks"]["worker_model"]), ("on", "m-mid"))
        self.assertIsNone(found["picked"], "the person picked the models: the routing chose nothing")
        self.assertIsNone(row["picked"])
        picked = {"level": 2, "main": {"model": "m-big", "reason": "flow"}, "worker": {"model": "m-mid", "reason": "level"}, "compact_percent": 60}
        config = autorun.config_of(self.root, TASK)
        (state_dir(self.root, TASK) / autorun.CONFIG_FILE).write_text(json.dumps(dict(config, picked=dict(picked, main_message={"id": "m-big"}))), encoding="utf-8")
        self.assertEqual(self.status()["picked"], picked, "what the routing chose, beside `picks` (`main_message` is the Start order's, not the page's)")
        self.assertEqual(taskagents.of(self.root, TASK, self.data())["subagents"]["picked"], picked)
        self.assertEqual(subagents.view(self.root, TASK)["status"]["picked"], picked)
        self.assertIsNone(subagents.status_of(self.data())["picked"], "no root and task: not known")

    def test_the_status_notes_say_when_there_is_no_credits_limit_or_the_spend_cannot_be_read(self) -> None:
        self.prepare()
        self.assertEqual(autorun.status(self.root, NAME)["notes"], [], "no run: nothing to warn about")
        self.on()
        none, unreadable = autorun.say("autorun.credits.none"), autorun.say("autorun.credits.unreadable")
        self.assertIn(none, autorun.status(self.root, NAME)["notes"])
        self.set(credits=100)
        self.spend(main=1.0)
        self.assertEqual(autorun.status(self.root, NAME)["notes"], [], "a limit is set and the spend is read")
        self.home.path().unlink()
        notes = autorun.status(self.root, NAME)["notes"]
        self.assertEqual((unreadable in notes, none in notes), (True, False))
        self.set(credits=None)
        self.assertIn(none, autorun.status(self.root, NAME)["notes"])
        autorun.turn_off(self.root, NAME, interactive=True)
        self.assertEqual(autorun.status(self.root, NAME)["notes"], [])

    def test_the_run_stops_with_budget_at_the_task_limit(self) -> None:
        self.prepare()
        self.on()
        self.set(credits=5)
        self.spend(main=2.0, sub=3.0)
        self.refusal_of(self.call(model="m"))
        self.assertEqual((self.run_state()["state"], self.run_state()["stopped"]["why"]), ("off", "budget"))

    def test_a_limit_changed_while_the_run_is_on_counts_at_the_next_call(self) -> None:
        """1.9.7 (the person asked): raised while the run is on, the next worker call goes through; lowered under what was spent, the next call ends the run with `budget`."""
        self.prepare()
        self.on()
        self.set(credits=4)
        self.spend(main=2.0, sub=1.0)
        self.set(credits=10)
        self.assertEqual(self.call(model="m"), {}, "raised: the run goes on, nothing is refused")
        self.assertEqual(self.run_state()["state"], "on")
        self.set(credits=2)
        self.refusal_of(self.call(model="m"))
        self.assertEqual((self.run_state()["state"], self.run_state()["stopped"]["why"]), ("off", "budget"))

    def test_a_task_limit_set_later_takes_over_from_the_old_run_limit(self) -> None:
        """1.9.7: a run switched on before 1.9.2 kept its own limit; once the person sets the task's limit, raising it lets the run go on."""
        self.prepare()
        self.on()
        self.own_budget(1.0)
        self.spend(main=2.0)
        self.set(credits=10)
        self.assertEqual(self.call(model="m"), {}, "the task's limit counts, not the old one")
        self.assertEqual(self.run_state()["state"], "on")

    def test_a_run_that_began_with_its_own_limit_is_still_read(self) -> None:
        self.prepare()
        self.on()
        self.own_budget(1.0)  # what an older `autorun on` wrote
        self.spend(main=2.0)
        self.refusal_of(self.call(model="m"))
        self.assertEqual(self.run_state()["stopped"]["why"], "budget")


class InjectTests(SubCase):
    """Step 13: the default agent is told about the workers switch while workers is 2 or more. What it is told goes by what it can do now (2026-12-18): the steps first, then the choice, and under autorun the call format alone."""

    KEYS = ("subagents.inject", "subagents.inject.plan", "subagents.inject.choice")

    def told(self, n: int = 2) -> List[str]:
        text = self.context(self.prompt("go on"))
        return [key for key in self.KEYS if subagents.say(key, n=n) in text]

    def test_the_line_is_in_the_prompt_context_only_with_workers_of_two_or_more(self) -> None:
        self.prepare()
        self.set(workers=2)
        self.assertEqual(self.told(), ["subagents.inject.choice"])
        self.set(workers=1)
        text = self.context(self.prompt("go on"))
        for key in self.KEYS:
            self.assertNotIn(subagents.say(key, n=2)[:12], text, key)
        self.set(workers=3)
        self.assertEqual(self.told(3), ["subagents.inject.choice"])

    def test_before_a_step_can_go_to_a_worker_one_short_line_asks_for_steps_that_stand_alone(self) -> None:
        self.new()
        self.set(workers=2)
        self.assertEqual(self.told(), ["subagents.inject.plan"], "no plan, the template's TODO.md")
        (self.task / "TODO.md").write_text(TODO, encoding="utf-8")
        self.assertEqual(self.told(), ["subagents.inject.plan"], "no plan yet, though TODO.md has an open step")
        self.write_plan()
        self.assertEqual(self.told(), ["subagents.inject.plan"], "the plan waits for its approval")
        line = messages.table("en")["subagents.inject.plan"]
        self.assertIn("(files: ...)", line)
        self.assertLess(len(line.split()), 60)

    def test_with_an_approved_plan_and_open_steps_the_choice_comes_first_then_the_call_format(self) -> None:
        self.prepare()
        self.set(workers=2)
        self.assertEqual(self.told(), ["subagents.inject.choice"])
        for lang in ("en", "zh"):
            table = messages.table(lang)
            head = table["subagents.inject.choice"].split("`Who does it:")[0]
            self.assertNotIn("TODO.md", head, "the choice and the line in LOG.md are said before the call format")
            self.assertIn("LOG.md", head)
            self.assertIn("(files: ...)", table["subagents.inject.choice"])
        english = messages.table("en")
        self.assertLessEqual(len(english["subagents.inject.choice"].split()), len(english["subagents.inject"].split()), "no more words on a prompt than before")
        chinese = messages.table("zh")
        self.assertLessEqual(len(chinese["subagents.inject.choice"]), len(chinese["subagents.inject"]), "nor more characters in Chinese")
        (self.task / "TODO.md").write_text("# TODO\n\n- [x] 改 a.sql\n", encoding="utf-8")
        self.assertEqual(self.told(), ["subagents.inject.plan"], "every step is ticked: nothing can go to a worker")
        for lang in ("en", "zh"):
            for words in ("yet", "When you write", "after the plan", "写 TODO.md 时", "还不能"):
                self.assertNotIn(words, messages.table(lang)["subagents.inject.plan"], "the short line also holds when the work is done: it does not say the plan or the steps are still to come")

    def test_a_run_that_is_on_keeps_the_call_format_and_is_told_no_choice(self) -> None:
        self.prepare()
        self.set(workers=2)
        self.on()
        self.assertEqual(self.told(), ["subagents.inject"])


class PolicyTests(unittest.TestCase):
    def test_max_workers_is_a_policy_key_with_a_default_of_three(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(subagents.settings(Path(folder)), {"max_workers": 3})
        shipped = json.loads((Path(__file__).resolve().parents[1] / "policies" / "task.json").read_text(encoding="utf-8"))
        self.assertEqual(shipped["subagents"], {"max_workers": 3})


if __name__ == "__main__":
    unittest.main()
