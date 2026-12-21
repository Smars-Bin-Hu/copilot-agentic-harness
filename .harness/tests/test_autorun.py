"""autorun (M13-1, beta): a person turns it on; the Stop hook pushes the agent on until a fact says stop."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import unittest
from unittest import mock
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Optional

import support  # noqa: F401  (puts the engine on sys.path)
from core import messages, setup, tasks
from modules.task import autorun, subagents, task as task_ops, tasklife, thinkfacts
from modules.task.common import CommandError, StateRefused
from support import payload, post_tool, pre_tool
from taskcase import NAME, SESSION, TASK, TaskCase

TODO = "# TODO\n\n- [ ] 改 a.sql\n- [ ] 写测试说明\n"


class AutorunCase(TaskCase):
    def prepare(self, review: bool = True, todo: str = TODO) -> None:
        """A task with an approved plan, steps, and checks on."""
        self.ready()
        (self.task / "TODO.md").write_text(todo, encoding="utf-8")
        if review:
            self.prompt("[review]=1 开始做")

    def on(self, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """No code is typed: the picks are in `options` (none: `auto`, since Harness cost optimization is on unless a test sets the policy `user` models to `me`)."""
        found = {} if options is None else options
        return autorun.turn_on(self.root, NAME, interactive=True, force=True, options=found)  # these tests are about autorun; whether the agent has stopped is tested in test_tasklife

    def cost_optimization(self, on: bool) -> None:
        """The person's setting `models` (`harness` is cost optimization on, the default; `me`: the person picks), written by the code that writes `user.override.json`."""
        setup.write(self.root, "user", {thinkfacts.MODE_KEY: "harness" if on else "me"})
        self.assertEqual(thinkfacts.mode(self.root), "harness" if on else "me")

    def own_budget(self, add: float) -> None:
        """A run that has a spend limit of its own in `.task/autorun.json`, as one switched on before the task had one limit: written by the code that writes the config, read again at every check."""
        from core.autorunfiles import state_dir
        from core.state import atomic_write

        config = dict(autorun.config_of(self.root, TASK), budget=autorun.config_for({}, [], autorun.settings(self.root), {"base_credits": 0.0, "add_credits": add})["budget"])
        atomic_write(state_dir(self.root, TASK) / autorun.CONFIG_FILE, config)

    def stop(self, **fields: Any) -> Dict[str, Any]:
        return self.hook(payload("Stop", SESSION, **fields))

    def run_state(self) -> Dict[str, Any]:
        return self.data()["autorun"]

    def tick(self, count: int) -> None:
        lines = TODO.splitlines()
        done = 0
        for index, line in enumerate(lines):
            if line.startswith("- [ ]") and done < count:
                lines[index] = line.replace("- [ ]", "- [x]", 1)
                done += 1
        (self.task / "TODO.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def start_args(self) -> list:
        """1.9.6: with steps open a check names its checkpoint: the one that is checked now."""
        from modules.task import taskreview

        found = taskreview.current(taskreview.checkpoints(self.root, TASK, tasks.read(self.root, TASK), walk=False))
        return ["--checkpoint", str(found["after"])] if found else []

    def pass_review(self) -> None:
        """One check that passed on the result as it is now."""
        from modules.task import taskreview

        self.run_cli("task", "review", "start", *self.start_args())
        taskreview.record(self.root, TASK, "VERDICT: PASS\n")


class TurnOnTests(AutorunCase):
    def test_it_is_the_persons_and_the_agent_cannot_run_it(self) -> None:
        self.prepare()
        self.assertIn("不由 agent 运行", self.refused("task", "autorun", "on"))
        output = self.hook(pre_tool(SESSION, "Bash", {"command": "harness task autorun on"}))
        self.assertEqual(self.decision(output), "deny")
        self.assertFalse(self.data().get("autorun"))

    def test_what_must_be_there_first(self) -> None:
        self.new()
        with self.assertRaises(CommandError) as caught:
            self.on()
        text = str(caught.exception)
        for needle in ("还没有计划", "TODO.md 里没有没勾的步骤"):
            self.assertIn(needle, text)  # the template's own line is not a step
        self.assertNotIn("Independent review", text, "independent review may be 0 now")
        self.prepare(review=False)
        self.assertEqual(self.data().get("review", {}).get("n", 0), 0)
        self.assertEqual(self.on()["autorun"], "on", "review 0 is allowed: the checkpoints are self-checks then")

    def test_nothing_is_asked_and_no_code_is_typed(self) -> None:
        self.prepare()
        with mock.patch("builtins.input", side_effect=AssertionError("a code was asked")), mock.patch("core.approval.ask", side_effect=AssertionError("a code was asked")):
            result = self.on()
        self.assertEqual((result["autorun"], result["open_steps"]), ("on", 2))
        run = self.run_state()
        self.assertEqual((run["state"], run["steps"]), ("on", 0))
        for gone in ("until", "max_steps"):
            self.assertNotIn(gone, run, "a run has no time limit and no step limit")
        self.assertEqual(self.data()["events"][-1]["what"], "autorun-on")
        self.assertFalse(hasattr(autorun, "code_source"), "the code source is gone")

    def test_in_mode_me_every_missing_pick_is_refused_by_name(self) -> None:
        self.prepare()
        self.cost_optimization(False)
        for given, missing in (
            ({}, "main_model, worker_model, compact_percent"),
            ({"manager_model": {"id": "m-big"}}, "worker_model, compact_percent"),
            ({"worker": {"default": "m-mid"}, "compact_percent": 50}, "main_model"),
            ({"manager_model": {"id": "m-big"}, "compact_percent": 50}, "worker_model"),
            ({"manager_model": {"id": "m-big"}, "worker": {"default": "m-mid"}}, "compact_percent"),
            ({"manager_model": {"id": "auto"}, "worker": {"default": "auto"}, "compact_percent": "auto"}, "main_model, worker_model, compact_percent"),  # `auto` is for cost optimization
        ):
            with self.assertRaises(CommandError, msg=given) as caught:
                self.on(options=given)
            self.assertEqual(str(caught.exception), autorun.say("subagents.deny.picks", missing=missing), given)
            self.assertFalse(self.data().get("autorun"), "a refused call switches nothing on")
        self.assertFalse(autorun.config_of(self.root, TASK))

    def test_in_mode_me_all_three_picks_switch_it_on_and_are_stored(self) -> None:
        self.prepare()
        self.cost_optimization(False)
        result = self.on(options={"manager_model": {"id": "m-big"}, "worker": {"default": "m-mid"}, "compact_percent": 55})
        self.assertEqual(result["picks"], {"main_model": "m-big", "worker_model": "m-mid", "compact_percent": 55, "cost_optimization": False})
        made = autorun.config_of(self.root, TASK)
        self.assertEqual((made["manager_model"], made["worker"]["default"], made["compact_percent"]), ({"id": "m-big"}, "m-mid", 55))
        self.assertEqual(self.run_state()["picks"], result["picks"])
        self.assertEqual(autorun.status(self.root, NAME)["picks"], result["picks"])

    def test_with_cost_optimization_on_a_missing_pick_is_stored_as_auto(self) -> None:
        self.prepare()
        self.cost_optimization(True)
        result = self.on()
        auto = {"main_model": "auto", "worker_model": "auto", "compact_percent": "auto", "cost_optimization": True}
        self.assertEqual(result["picks"], auto)
        made = autorun.config_of(self.root, TASK)
        self.assertEqual((made["manager_model"], made["worker"]["default"], made["compact_percent"]), ({"id": "auto"}, "auto", "auto"))
        self.assertEqual(autorun.status(self.root, NAME)["picks"], auto)
        self.assertEqual(subagents.status(self.root, NAME)["subagents"]["picks"], auto)

    def test_with_cost_optimization_on_a_pick_that_is_given_is_kept_and_the_rest_is_auto(self) -> None:
        self.prepare()
        self.cost_optimization(True)
        result = self.on(options={"worker": {"default": "m-mid"}})
        self.assertEqual(result["picks"], {"main_model": "auto", "worker_model": "m-mid", "compact_percent": "auto", "cost_optimization": True})

    def test_the_percent_is_1_to_95_and_a_bad_value_is_refused_whatever_the_mode(self) -> None:
        self.prepare()
        for on in (True, False):
            self.cost_optimization(on)
            for bad in (0, 96, -1, True, 1.5, "70"):
                with self.assertRaises(CommandError, msg=(on, bad)):
                    self.on(options={"manager_model": {"id": "m-big"}, "worker": {"default": "m-mid"}, "compact_percent": bad})
        self.assertFalse(self.data().get("autorun"))
        self.cost_optimization(False)
        for good in (1, 95):
            self.assertEqual(self.on(options={"manager_model": {"id": "m-big"}, "worker": {"default": "m-mid"}, "compact_percent": good})["picks"]["compact_percent"], good)
            autorun.turn_off(self.root, NAME, interactive=True)

    def test_a_model_given_as_a_text_is_the_id(self) -> None:
        self.prepare()
        self.cost_optimization(False)
        result = self.on(options={"manager_model": "m-big", "worker": "m-mid", "compact_percent": 40})
        self.assertEqual((result["picks"]["main_model"], result["picks"]["worker_model"]), ("m-big", "m-mid"))
        self.assertEqual(autorun.config_of(self.root, TASK)["manager_model"], {"id": "m-big"})

    def test_turning_it_on_ends_a_pause_in_the_events_too(self) -> None:
        """A pause with no end in the events counted all the time after it as aside: every later wait read 0."""
        self.prepare()
        self.stop()
        tasklife.pause(self.root, NAME, interactive=True)
        self.on()
        data = self.data()
        self.assertFalse(data.get("paused"))
        self.assertEqual([item["what"] for item in data["events"]][-3:], ["pause", "unpause", "autorun-on"])
        self.assertGreater(tasklife.waited_since(data, (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()), 3500)

    def test_the_status_word_is_off_or_on(self) -> None:
        self.prepare()
        self.assertEqual(autorun.status(self.root, NAME)["autorun"], "off")
        self.assertEqual(autorun.status(self.root, NAME)["picks"]["main_model"], None)
        self.on()
        self.assertEqual(autorun.status(self.root, NAME)["autorun"], "on")
        autorun.turn_off(self.root, NAME, interactive=True)
        self.assertEqual(autorun.status(self.root, NAME)["autorun"], "off")


class PlanConnectionsTests(AutorunCase):
    """The `Connections:` line of PLAN.md: read strictly (`planconns.read`), written by `task conns`, and a gate for the plan's approval and for the autorun switch."""

    REAL = (  # the connection lines of nine real walk plans, as written: (label, line, state)
        ("A-park", "Connections: none", "none"),
        ("A", "Connections: ado", "bad"),
        ("AR", "Connections: ado", "bad"),
        ("ARW", "Connections: none", "none"),
        ("AW", "Connections: ado", "bad"),
        ("N", "Connections: ado (only the note on work item 300109 after the promote)", "bad"),
        ("R", "Connections: ado (the note on ado:300101 after the promote).", "bad"),
        ("RW", "Connections: ado (only for the note on ado:300108 after the promote)", "bad"),
        ("W", "Connections: none (the note on ado:300105 after the promote goes through the gate as a held write).", "bad"),
    )

    def setUp(self) -> None:
        super().setUp()
        from support import use_packs

        use_packs(self.root, "sqlserver", "ado")  # `ado` opens by linked items; `orders-dev` and `files-ist` open whole
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {
            "orders-dev": {"type": "sqlserver", "env": "dev", "host": "localhost", "port": "14332", "auth": "sql"},
            "files-ist": {"type": "sqlserver", "env": "ist", "host": "localhost", "port": "14331", "auth": "sql"},
            "ado": {"type": "azure-devops", "env": "none", "org": "acme", "project": "demo"}}}), encoding="utf-8")

    def plan_with(self, line: str, approve: bool = True) -> None:
        from taskcase import PLAN_BARE

        self.new()
        self.write_plan(PLAN_BARE + ("\n" + line + "\n" if line else ""))
        if approve:
            self.approve_plan()
            self.commit_message()
            (self.task / "TODO.md").write_text(TODO, encoding="utf-8")

    def read(self) -> Dict[str, Any]:
        from modules.task import planconns

        return planconns.read(self.root, TASK)

    def open_for_task(self, *names: str) -> None:
        with task_ops.locked(self.root, TASK) as data:  # as the person's switch in This task writes it
            data[tasklife.ALLOW_KEY] = {name: {"at": "2026-12-17T00:00:00+00:00", "env": "dev"} for name in names}

    def test_the_nine_real_lines_are_read_as_the_walk_needs_them(self) -> None:
        self.plan_with("", approve=False)
        from taskcase import PLAN_BARE

        for label, line, state in self.REAL:
            self.write_plan(PLAN_BARE + "\n" + line + "\n")
            found = self.read()
            self.assertEqual(found["state"], state, label)
            self.assertEqual(found["names"], [], label)
            if state == "bad":
                self.assertEqual(found["bad"], [line[len("Connections: "):]], label)

    def test_a_connection_that_never_opens_whole_is_not_named(self) -> None:
        """A PROD connection that is not declared read-only is never opened for a task (`task allow` refuses it): on the line it would keep autorun shut for good."""
        from modules.task import planconns
        from taskcase import PLAN_BARE

        path = self.root / ".harness/policies/connections.company.json"
        held = json.loads(path.read_text(encoding="utf-8"))
        held["connections"]["orders-prod"] = {"type": "sqlserver", "env": "prod", "host": "localhost", "port": "14333", "auth": "sql"}
        path.write_text(json.dumps(held), encoding="utf-8")
        self.plan_with("", approve=False)
        self.assertEqual(planconns.kind_of(self.root, "orders-prod"), "no")
        self.assertEqual(planconns.kind_of(self.root, "orders-dev"), "whole")
        self.assertEqual(planconns.kind_of(self.root, "ado"), "items")
        self.write_plan(PLAN_BARE + "\nConnections: orders-dev, orders-prod\n")
        self.assertEqual(self.read(), {"state": "bad", "names": ["orders-dev"], "bad": ["orders-prod"]})
        with self.assertRaises(CommandError) as refused:
            planconns.write(self.root, TASK, ["orders-prod"], False)
        self.assertIn("orders-prod", str(refused.exception))
        self.assertEqual(str(refused.exception), messages.text("conns.cmd.noopen", name="orders-prod"))

    def test_a_system_that_runs_on_another_connection_is_not_named(self) -> None:
        """The Open to the agent list does not show such a system (it opens with its connection): on the line it could never be opened."""
        from unittest import mock

        from modules.task import planconns
        from taskcase import PLAN_BARE

        self.plan_with("", approve=False)
        real = planconns._systems(self.root)
        with mock.patch.object(planconns, "_systems", return_value={**real, "orders-dev-jobs": {**real["orders-dev"], "base": "orders-dev"}}):
            self.assertEqual(planconns.kind_of(self.root, "orders-dev-jobs"), "rider")
            self.write_plan(PLAN_BARE + "\nConnections: orders-dev-jobs\n")
            self.assertEqual(self.read(), {"state": "bad", "names": [], "bad": ["orders-dev-jobs"]})
            with self.assertRaises(CommandError) as refused:
                planconns.write(self.root, TASK, ["orders-dev-jobs"], False)
            self.assertEqual(str(refused.exception), messages.text("conns.cmd.rider", name="orders-dev-jobs", base="orders-dev"))

    def test_the_markdown_the_old_reader_took_is_still_taken(self) -> None:
        from taskcase import PLAN_BARE

        self.plan_with("", approve=False)
        for line in ("- **Connections:** `Orders-Dev`, files-ist，orders-dev", "* **Connections**: orders-dev，`files-ist`", "CONNECTIONS: Orders-Dev, FILES-IST"):
            self.write_plan(PLAN_BARE + "\n" + line + "\n")
            self.assertEqual(self.read(), {"state": "ok", "names": ["orders-dev", "files-ist"], "bad": []}, line)
        self.write_plan(PLAN_BARE + "\nConnections: orders-dev; files-ist\n")
        self.assertEqual(self.read()["state"], "bad", "a semicolon is not a separator")
        self.write_plan(PLAN_BARE + "\n**Connections: none**\n")
        self.assertEqual(self.read()["state"], "none")

    def test_no_plan_no_line_or_an_empty_line_is_missing_and_only_the_first_line_counts(self) -> None:
        from taskcase import PLAN_BARE

        self.new()
        self.assertEqual(self.read()["state"], "missing", "no plan yet")
        for text in (PLAN_BARE, PLAN_BARE + "\nConnections:\n", PLAN_BARE + "\nSee the connections of the team.\n"):
            self.write_plan(text)
            self.assertEqual(self.read(), {"state": "missing", "names": [], "bad": []}, text)
        self.write_plan(PLAN_BARE + "\nConnections: none\nConnections: orders-dev\n")
        self.assertEqual(self.read()["state"], "none")

    def test_a_part_that_is_not_a_connection_makes_the_line_bad_and_is_quoted_as_written(self) -> None:
        from taskcase import PLAN_BARE

        self.plan_with("", approve=False)
        cases = (
            ("Connections: orders-dev, nowhere", ["orders-dev"], ["nowhere"]),
            ("Connections: orders-dev (only a read), files-ist", ["files-ist"], ["orders-dev (only a read)"]),
            ("Connections: none, orders-dev", ["orders-dev"], ["none"]),
            ("Connections: orders-dev, ado", ["orders-dev"], ["ado"]),
        )
        for line, names, bad in cases:
            self.write_plan(PLAN_BARE + "\n" + line + "\n")
            self.assertEqual(self.read(), {"state": "bad", "names": names, "bad": bad}, line)

    def test_the_plan_is_not_approved_without_a_readable_line(self) -> None:
        from taskcase import PLAN_BARE

        self.new()
        self.write_req()
        self.confirm_req()
        for line in ("", "Connections: ado", "Connections: orders-dev (note)"):
            self.write_plan(PLAN_BARE + ("\n" + line + "\n" if line else ""))
            with self.assertRaises(CommandError, msg=line) as caught:
                self.approve_plan(with_req=False, with_conns=False)
            self.assertIn("task conns", str(caught.exception), line)
            self.assertFalse(tasks.plan_approved(self.root, TASK, self.data()), line)
        self.write_plan(PLAN_BARE + "\nConnections: orders-dev\n")
        self.approve_plan(with_req=False)
        self.assertTrue(tasks.plan_approved(self.root, TASK, self.data()))

    def test_the_command_writes_the_line_replaces_it_and_says_what_is_open(self) -> None:
        from taskcase import PLAN_BARE

        self.plan_with("", approve=False)
        self.open_for_task("orders-dev")
        done = self.run_cli("task", "conns", TASK, "orders-dev", "Files-IST", "orders-dev")
        self.assertEqual(done["line"], "Connections: orders-dev, files-ist")
        self.assertEqual(done["conns"], {"orders-dev": True, "files-ist": False})
        text = (self.task / "PLAN.md").read_text(encoding="utf-8")
        self.assertTrue(text.endswith("\n\nConnections: orders-dev, files-ist\n"), text)
        self.assertEqual(self.read(), {"state": "ok", "names": ["orders-dev", "files-ist"], "bad": []})
        self.run_cli("task", "conns", TASK, "--none")
        text = (self.task / "PLAN.md").read_text(encoding="utf-8")
        self.assertEqual(text.count("Connections:"), 1)
        self.assertTrue(text.endswith("Connections: none\n"), text)
        self.assertEqual(self.read()["state"], "none")

    def test_a_plan_that_was_approved_is_to_be_approved_again_and_the_command_says_so(self) -> None:
        self.plan_with("Connections: none")
        done = self.run_cli("task", "conns", TASK, "orders-dev")
        self.assertIn(messages.text("conns.cmd.again").strip(), done["next"])
        self.assertFalse(tasks.plan_approved(self.root, TASK, self.data()))

    def test_the_command_refuses_what_it_cannot_write(self) -> None:
        self.new()
        self.assertIn("PLAN.md", self.refused("task", "conns", TASK, "orders-dev"))  # no plan yet
        self.write_plan(__import__("taskcase").PLAN_BARE)
        self.assertIn("--none", self.refused("task", "conns", TASK), "neither names nor --none")
        self.assertIn("--none", self.refused("task", "conns", TASK, "orders-dev", "--none"), "both")
        lists = self.refused("task", "conns", TASK, "nowhere")
        for name in ("nowhere", "orders-dev", "files-ist"):
            self.assertIn(name, lists)
        self.assertEqual(self.refused("task", "conns", TASK, "ado").strip(), "harness: " + messages.text("conns.cmd.items", name="ado"))
        self.assertNotIn("Connections:", (self.task / "PLAN.md").read_text(encoding="utf-8"), "a refusal writes nothing")

    def test_the_command_refuses_while_autorun_is_live(self) -> None:
        self.plan_with("Connections: none")
        self.on()
        before = (self.task / "PLAN.md").read_text(encoding="utf-8")
        self.assertIn("QUESTIONS.md", self.refused("task", "conns", TASK, "orders-dev"))
        self.assertEqual((self.task / "PLAN.md").read_text(encoding="utf-8"), before)

    def test_the_agent_may_run_the_command(self) -> None:
        self.plan_with("", approve=False)
        output = self.hook(pre_tool(SESSION, "Bash", {"command": f"harness task conns {TASK} --none"}))
        self.assertNotEqual(self.decision(output), "deny", output)

    def test_no_line_stops_the_switch_and_the_page_asks_the_agent(self) -> None:
        from taskcase import PLAN_BARE

        self.plan_with("Connections: none")
        self.write_plan(PLAN_BARE)  # a plan that was approved with a line, and lost it
        found = autorun.needs(self.root, TASK, self.data())
        self.assertIn("conn", found)
        words = " ".join(autorun.requirements(self.root, TASK, self.data(), page=True))
        self.assertIn("task conns", " ".join(autorun.requirements(self.root, TASK, self.data())), "the terminal's words name the command")
        self.assertTrue(autorun.ask_text(["conn"], line_missing=True), "the board's button asks the agent for the line")
        self.assertIn("task conns", autorun.ask_text(["conn"], line_missing=True))
        self.assertNotIn("task conns", words, "the board's words name no command")
        with self.assertRaises(CommandError):
            self.on()

    def test_a_closed_name_stops_the_switch_with_the_names_and_an_open_one_lets_it_start(self) -> None:
        self.plan_with("Connections: orders-dev, files-ist")
        with self.assertRaises(CommandError) as caught:
            self.on()
        self.assertIn("orders-dev, files-ist", str(caught.exception))
        self.assertEqual(autorun.needs(self.root, TASK, self.data()), ["conn"])
        self.assertIn("orders-dev, files-ist", " ".join(autorun.requirements(self.root, TASK, self.data(), page=True)))
        self.assertEqual(autorun.ask_text(["conn"]), "", "the agent cannot open a connection: no button for it")
        self.open_for_task("orders-dev")
        self.assertEqual(autorun.needs(self.root, TASK, self.data()), ["conn"])
        self.assertIn("files-ist", autorun.requirements(self.root, TASK, self.data(), page=True)[0])
        self.assertNotIn("orders-dev", autorun.requirements(self.root, TASK, self.data(), page=True)[0])
        self.open_for_task("orders-dev", "files-ist")
        self.assertEqual(autorun.needs(self.root, TASK, self.data()), [])
        self.assertEqual(self.on()["autorun"], "on")

    def test_none_starts(self) -> None:
        self.plan_with("Connections: none")
        self.assertEqual(self.on()["autorun"], "on")


class PushTests(AutorunCase):
    def test_a_stop_is_pushed_on_to_the_next_open_step_again_and_again(self) -> None:
        self.prepare()
        self.on()
        first = self.stop()
        self.assertEqual(first.get("decision"), "block", first)
        self.assertIn("第 1 次", first["reason"])
        self.assertIn("「改 a.sql」", first["reason"])
        self.tick(1)
        second = self.stop(stop_hook_active=True)  # pushed before: it is pushed again all the same
        self.assertEqual(second.get("decision"), "block", second)
        self.assertIn("「写测试说明」", second["reason"])
        self.assertEqual(self.run_state()["steps"], 2)
        self.assertIsNone(self.data()["waiting"])

    def test_a_task_that_is_not_in_autorun_stops_as_before(self) -> None:
        self.prepare(review=False)
        policy = self.root / ".harness" / "policies" / "task.json"  # the fixture's REQ.md still holds template text written in this prompt: the files push (test_files_stop) is not what this test is about
        policy.write_text(json.dumps(dict(json.loads(policy.read_text(encoding="utf-8")), files_reminder=False)), encoding="utf-8")
        before = self.data()["updated_at"]
        self.assertNotEqual(self.stop().get("decision"), "block")
        self.assertEqual(self.data()["updated_at"], before)

    def test_all_ticked_but_not_checked_it_is_sent_to_the_check_then_to_the_promote_plan_then_it_is_done(self) -> None:
        self.prepare()
        self.fetch("repo_b/src/a.sql")
        self.dev("repo_b/src/a.sql", "select 1, 2;\n")
        self.on()
        self.tick(2)
        pushed = self.stop()
        self.assertIn("独立检查还没通过", pushed["reason"])
        self.pass_review()
        pushed = self.stop()
        self.assertIn("task promote --dry-run", pushed["reason"])
        self.run_cli("task", "promote", "--dry-run")
        self.assertNotEqual(self.stop().get("decision"), "block")
        run = self.run_state()
        self.assertEqual((run["state"], run["stopped"]["why"]), ("off", "done"))
        row = self.run_cli("task", "list")["tasks"][0]
        self.assertEqual(row["waiting_why"], "promote")  # the approval that waits says more than "autorun stopped"

    def test_the_stop_hook_pushes_to_the_checkpoint_before_the_next_step_and_a_self_check_ends_the_run(self) -> None:
        self.prepare(review=False, todo="# TODO\n\n- [ ] first [check]\n- [ ] second\n")
        self.on()
        (self.task / "TODO.md").write_text("# TODO\n\n- [x] first [check]\n- [ ] second\n", encoding="utf-8")
        pushed = self.stop()
        self.assertEqual(pushed.get("decision"), "block", pushed)
        self.assertIn("review self", pushed["reason"])
        self.assertNotIn("「second」", pushed["reason"])
        self.run_cli("task", "review", "self", "--verdict", "PASS", "--note", "first step read against REQ.md")
        self.assertIn("「second」", self.stop(stop_hook_active=True)["reason"])
        (self.task / "TODO.md").write_text("# TODO\n\n- [x] first [check]\n- [x] second\n", encoding="utf-8")
        self.assertIn("review self", self.stop(stop_hook_active=True)["reason"], "the last checkpoint is a self-check: the run is not done before it")
        self.run_cli("task", "review", "self", "--verdict", "PASS", "--note", "the whole result read against REQ.md")
        self.assertNotEqual(self.stop(stop_hook_active=True).get("decision"), "block")
        self.assertEqual(self.run_state()["stopped"]["why"], "done")

    def test_the_prompt_says_autorun_is_on(self) -> None:
        self.prepare()
        self.on()
        self.assertIn("autorun 开着", self.context(self.prompt("开始")))


class StopTests(AutorunCase):
    def ended(self) -> str:
        output = self.stop()
        self.assertNotEqual(output.get("decision"), "block", output)
        run = self.run_state()
        self.assertEqual(run["state"], "off")
        return run["stopped"]["why"]

    def change(self, **fields: Any) -> None:
        path = self.task / ".task" / "task.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["autorun"].update(fields)
        path.write_text(json.dumps(data), encoding="utf-8")

    def questions(self) -> list:
        from core.autorunfiles import questions_of

        return questions_of(self.root, TASK)

    def todo_text(self) -> str:
        return (self.task / "TODO.md").read_text(encoding="utf-8")

    def test_no_time_and_no_step_limit_stops_a_run(self) -> None:
        self.prepare()
        self.on()
        self.change(steps=10 ** 6, until=(datetime.now(timezone.utc) - timedelta(days=3)).isoformat(), max_steps=1, max_stalls=100)  # an old record that still holds both caps
        output = self.stop()
        self.assertEqual(output.get("decision"), "block", output)
        self.assertEqual(self.run_state()["state"], "on")
        self.assertIsNone(self.run_state()["stopped"])

    def test_nothing_moved_three_times_in_a_row_parks_the_step_and_asks_and_goes_on(self) -> None:
        self.prepare()
        self.on()
        for _ in range(3):  # the first round sets the mark, the next two move nothing
            self.assertEqual(self.stop().get("decision"), "block")
        self.assertEqual(self.run_state()["stalls"], 2)
        fourth = self.stop()  # the third round with nothing moved: step 1 is parked, the run goes on with step 2
        self.assertEqual(fourth.get("decision"), "block", fourth)
        self.assertIn("「写测试说明」", fourth["reason"])
        self.assertIn("- [?] 改 a.sql", self.todo_text())
        self.assertIn("- [ ] 写测试说明", self.todo_text())
        found = self.questions()
        self.assertEqual([(item["id"], item["step"], item["took"], item["open"]) for item in found], [("Q1", 1, "none", True)])
        self.assertEqual(found[0]["text"], autorun.say("autorun.question.stalled", rounds=3, what="改 a.sql"))
        self.assertTrue(found[0]["text"].endswith("改 a.sql"))
        run = self.run_state()
        self.assertEqual((run["state"], run["stalls"]), ("on", 0), "the count starts again")

    def test_when_the_last_open_step_is_parked_and_nothing_else_can_move_the_run_waits_in_the_questions_state(self) -> None:
        self.prepare(todo="# TODO\n\n- [ ] only step\n")
        self.on()
        for _ in range(3):
            self.stop()
        self.assertNotEqual(self.stop().get("decision"), "block")  # the fourth Stop parks the step, and the run waits at once
        self.assertEqual(self.run_state()["state"], "questions", "the only step is parked: its checkpoint waits (nothing of its own is done), so no check is pushed and nothing can move")
        self.assertEqual([item["step"] for item in self.questions()], [1], "no question beyond the stall's")
        self.assertNotEqual(self.stop().get("decision"), "block")
        self.assertEqual(self.run_state()["state"], "questions", "no step can move and a question is open")
        self.assertIsNone(self.run_state()["stopped"])
        self.assertIsNone(autorun.on_stop(self.root, TASK), "nothing is pushed in that state")

    def test_the_agent_cannot_deliver_while_the_run_is_on_or_waits_for_answers(self) -> None:  # W12-01: five deliveries in one run, and "Accept" beside "Autorun waits for your answers"
        self.prepare(review=False, todo="# TODO\n\n- [ ] only step\n")
        self.on()
        said = self.refused("task", "deliver", "--task", TASK, "--summary", "done", "--todo-open", "lab run")
        self.assertIn(autorun.say("accept.autorun"), said)
        for _ in range(4):
            self.stop()
        self.assertEqual(self.run_state()["state"], "questions")
        self.assertIn(autorun.say("accept.autorun"), self.refused("task", "deliver", "--task", TASK, "--summary", "done", "--todo-open", "lab run"))
        self.assertNotIn("deliver", self.data(), "nothing was delivered: the task does not wait for an Accept")
        self.assertNotEqual(tasklife.waiting(self.root, TASK, self.data())["why"], "accept")
        autorun.turn_off(self.root, TASK, interactive=True)
        self.assertTrue(self.run_cli("task", "deliver", "--task", TASK, "--summary", "done", "--todo-open", "lab run")["delivered"], "a run that ended no longer stands in the way")

    def test_the_push_promises_no_check_of_a_parked_step_after_its_answer(self) -> None:  # W12-02: a self PASS stays counted after the answer (`taskreview.checkpoints`); `answer` makes no new check
        from core import messages

        for language in ("en", "zh"):
            for key in ("autorun.next.review", "autorun.next.checkpoint"):
                text = messages.table(language)[key]
                self.assertNotIn("after their answers", text, (language, key))
                self.assertNotIn("等答复后再查", text, (language, key))

    def test_a_plan_that_was_changed_stops_the_run_as_integrity(self) -> None:
        self.prepare()
        self.on()
        self.write_plan("# 另一份计划\n")
        output = self.stop()
        self.assertNotEqual(output.get("decision"), "block", output)
        run = self.run_state()
        self.assertEqual((run["state"], run["stopped"]["why"]), ("off", "integrity"))
        self.assertIn("PLAN.md", run["stopped"]["detail"])

    def test_a_changed_guardrail_file_stops_the_run_and_names_it(self) -> None:
        """The change is made the way the integrity module sees one: it accepts the files, then one of them changes."""
        import integrity

        self.prepare()
        self.on()
        guarded = self.root / ".harness" / "engine" / "core" / "zz_integrity_probe.py"
        guarded.parent.mkdir(parents=True, exist_ok=True)
        guarded.write_text("VALUE = 1\n", encoding="utf-8")
        lists = str(self.root / "integrity-lists")
        self.env = dict(self.env, HARNESS_INTEGRITY_DIR=lists)  # the Stop hook is a process of its own: it reads the same lists
        with mock.patch.dict("os.environ", {"HARNESS_INTEGRITY_DIR": lists}):
            integrity.accept(self.root)
            self.assertEqual(integrity.status(self.root), ("", ""))
            self.assertEqual(autorun.integrity_problem(self.root), "")
            self.assertEqual(self.stop().get("decision"), "block", "all as accepted: the run goes on")
            guarded.write_text("VALUE = 2  # changed\n", encoding="utf-8")
            self.assertIn("zz_integrity_probe.py", integrity.status(self.root)[0])
            output = self.stop()
            self.assertNotEqual(output.get("decision"), "block", output)
            run = self.run_state()
            self.assertEqual((run["state"], run["stopped"]["why"]), ("off", "integrity"))
            self.assertIn("zz_integrity_probe.py", run["stopped"]["detail"])

    def test_the_integrity_check_that_cannot_run_counts_as_a_problem(self) -> None:
        self.prepare()
        self.on()
        with mock.patch("integrity.status", side_effect=OSError("disk")):
            self.assertIn("OSError", autorun.integrity_problem(self.root))
            self.assertIsNone(autorun.on_stop(self.root, TASK))  # in this process: the check is patched
        self.assertEqual(self.run_state()["stopped"]["why"], "integrity")
        self.assertIn("OSError", self.run_state()["stopped"]["detail"])

    def test_the_checks_ran_out_parks_the_checkpoint_asks_and_goes_on_past_it(self) -> None:
        from modules.task import taskreview

        self.prepare(todo="# TODO\n\n- [ ] first [check]\n- [ ] second\n")
        self.dev("notes.md", "v1\n")
        self.on()
        (self.task / "TODO.md").write_text("# TODO\n\n- [x] first [check]\n- [ ] second\n", encoding="utf-8")
        for _ in range(3):  # n + 2
            self.run_cli("task", "review", "start", *self.start_args())
            taskreview.record(self.root, TASK, "VERDICT: FAIL\n- DEV/notes.md:1 the rows are wrong | basis: REQ.md\n")
        output = self.stop()
        self.assertEqual(output.get("decision"), "block", output)
        self.assertIn("「second」", output["reason"], "the barrier is gone: the step after the checkpoint is handed out")
        self.assertEqual(self.data()["review"]["parked_at"], [1])
        found = self.questions()
        self.assertEqual([(item["step"], item["checkpoint"], item["took"]) for item in found], [(1, 1, "none")])
        self.assertEqual(found[0]["text"], autorun.say("autorun.question.checks", after=1, finding="DEV/notes.md:1 the rows are wrong / basis: REQ.md"))  # the model's ` | ` is no field mark in the file
        self.assertEqual(autorun.taskreview.checkpoints(self.root, TASK, self.data())[0]["verdict"], "parked")
        self.assertEqual(self.run_state()["state"], "on")
        self.stop(stop_hook_active=True)
        self.assertEqual(len(self.questions()), 1, "the same checkpoint is parked once")

    def test_the_answer_of_a_check_question_takes_the_checkpoint_off_the_parked_list_and_gives_it_more_checks(self) -> None:
        from modules.task import taskreview

        self.prepare(todo="# TODO\n\n- [ ] first [check]\n- [ ] second\n")
        self.dev("notes.md", "v1\n")
        self.on()
        (self.task / "TODO.md").write_text("# TODO\n\n- [x] first [check]\n- [ ] second\n", encoding="utf-8")
        for _ in range(3):  # n + 2
            self.run_cli("task", "review", "start", *self.start_args())
            taskreview.record(self.root, TASK, "VERDICT: FAIL\n- DEV/notes.md:1 the rows are wrong | basis: REQ.md\n")
        self.stop()
        self.assertEqual(self.data()["review"]["parked_at"], [1])
        before = taskreview.checkpoints(self.root, TASK, self.data())[0]
        self.assertEqual((before["verdict"], before["used"], before["checks_max"]), ("parked", 3, 3))
        found = autorun.answer(self.root, NAME, [{"id": self.questions()[0]["id"], "text": "look again"}], interactive=True)
        self.assertEqual(found["answered"], ["Q1"])
        review = self.data()["review"]
        self.assertEqual(review["parked_at"], [], "the checkpoint is no longer parked")
        self.assertEqual(review["extras"], {"1": taskreview.settings(self.root)["extra_checks"]}, "the store `review extend` writes")
        after = taskreview.checkpoints(self.root, TASK, self.data())[0]
        self.assertEqual((after["verdict"], after["checks_max"] - after["used"]), ("open", taskreview.settings(self.root)["extra_checks"]), "the run checks it again")

    def test_a_self_check_that_ran_out_is_parked_the_same_way(self) -> None:
        self.prepare(review=False, todo="# TODO\n\n- [x] first [check]\n- [ ] second\n")
        self.on()
        for number in range(3):  # 1 + 2
            self.run_cli("task", "review", "self", "--verdict", "FAIL", "--note", f"the rows are wrong {number}")
        output = self.stop()
        self.assertEqual(output.get("decision"), "block", output)
        self.assertIn("「second」", output["reason"])
        self.assertEqual(self.questions()[0]["text"], autorun.say("autorun.question.checks", after=1, finding="the rows are wrong 2"))

    def test_the_push_for_a_step_names_the_parked_steps_before_it_and_says_how_to_note_a_lean(self) -> None:
        self.prepare(review=False, todo="# TODO\n\n- [x] one\n- [?] two\n- [ ] three\n- [ ] four [check]\n")
        self.on()
        output = self.stop()
        self.assertEqual(output.get("decision"), "block", output)
        self.assertIn("「three」", output["reason"])
        self.assertIn(autorun.say("autorun.next.leans", steps="2"), output["reason"])
        self.assertIn("(needs: N)", output["reason"])

    def test_the_push_for_a_step_has_no_lean_sentence_when_nothing_is_parked(self) -> None:
        self.prepare(review=False, todo="# TODO\n\n- [x] one\n- [ ] two\n- [ ] three [check]\n")
        self.on()
        output = self.stop()
        self.assertEqual(output.get("decision"), "block", output)
        self.assertIn("「two」", output["reason"])
        self.assertNotIn(autorun.say("autorun.next.leans", steps="").split(":")[0], output["reason"])
        self.assertNotIn("(needs: N)", output["reason"])

    def test_a_check_question_the_agent_wrote_parks_its_checkpoint_at_once_and_the_run_goes_to_the_questions_without_a_stall(self) -> None:
        """The replay of a real run: step 2 parked with Q1, steps 3 and 4 done, one self-check of the last checkpoint failed, and the agent wrote `Q2 (check 4)` itself."""
        self.prepare(review=False, todo="# TODO\n\n- [ ] one\n- [ ] two [check]\n- [ ] three\n- [ ] four [check]\n")
        self.on()
        (self.task / "TODO.md").write_text("# TODO\n\n- [x] one\n- [?] two [check]\n- [x] three (needs: 2)\n- [x] four [check]\n", encoding="utf-8")
        (self.task / "QUESTIONS.md").write_text("# Open questions\n\n- [ ] Q1 (step 2) Who signs off? | took: none\n", encoding="utf-8")
        self.run_cli("task", "review", "self", "--verdict", "PASS", "--note", "step 1 and 2 as far as they go")
        self.run_cli("task", "review", "self", "--verdict", "FAIL", "--note", "the term is not defined")
        with (self.task / "QUESTIONS.md").open("a", encoding="utf-8") as handle:
            handle.write("- [ ] Q2 (check 4) The plan wants a term that no file defines. Add it? | took: none\n")
        before = (self.task / "QUESTIONS.md").read_text(encoding="utf-8")
        output = self.stop()
        self.assertNotEqual(output.get("decision"), "block", output)
        self.assertEqual(self.run_state()["state"], "questions")
        self.assertEqual(self.data()["review"]["parked_at"], [4])
        self.assertEqual(self.run_state()["stalls"], 0)
        self.assertEqual((self.task / "QUESTIONS.md").read_text(encoding="utf-8"), before, "no new question")
        answered = autorun.answer(self.root, NAME, [{"id": "Q1", "text": "Ada"}, {"id": "Q2", "text": "add it"}], interactive=True)
        self.assertEqual(answered["open"], [])
        self.assertEqual(self.data()["review"]["parked_at"], [], "the answer gives the checks back")

    def test_a_stall_on_a_step_or_checkpoint_that_has_a_question_open_writes_no_new_line(self) -> None:
        self.prepare()
        self.on()
        (self.task / "QUESTIONS.md").write_text("# Open questions\n\n- [ ] Q1 (step 1) Which file? | took: none\n", encoding="utf-8")
        for _ in range(3):
            self.stop()
        self.stop()
        self.assertIn("- [?] 改 a.sql", self.todo_text())
        self.assertEqual([item["id"] for item in self.questions()], ["Q1"], "the step is parked without a second question")

    def test_the_checks_ran_out_with_autorun_off_still_stops_as_before(self) -> None:
        from modules.task import taskreview

        self.prepare()
        self.dev("notes.md", "v1\n")
        self.tick(2)
        for number in range(3):  # n + 2
            self.dev("notes.md", f"fix {number}\n")  # out of autorun, work that did not change since its FAIL is not checked again
            self.run_cli("task", "review", "start", *self.start_args())
            taskreview.record(self.root, TASK, "VERDICT: FAIL\n- DEV/notes.md:1 x | basis: REQ.md\n")
        self.assertEqual(autorun.on_stop(self.root, TASK), None)  # not in autorun: nothing is written
        self.assertNotIn("parked_at", self.data()["review"])
        self.assertEqual(self.questions(), [])
        self.assertTrue(self.refused("task", "review", "start", *self.start_args()), "the limit refuses a new check: the person decides (More checks / Waive checks)")

    def test_a_handoff_parks_the_step_it_belongs_to_and_asks_what_to_run(self) -> None:
        self.prepare()
        self.on()
        self.run_cli("task", "handoff", "run", "--env", "DEV", "--what", "run load.sql on DEV and send the row count")
        output = self.stop()
        self.assertEqual(output.get("decision"), "block", output)
        self.assertIn("「写测试说明」", output["reason"], "the run goes on with the next step")
        self.assertIn("- [?] 改 a.sql", self.todo_text())
        found = self.questions()
        self.assertEqual([(item["step"], item["took"]) for item in found], [(1, "none")])
        self.assertEqual(found[0]["text"], autorun.say("autorun.question.handoff", env="DEV", what="run load.sql on DEV and send the row count"))
        self.assertEqual(self.run_state()["state"], "on")
        self.stop(stop_hook_active=True)
        self.assertEqual(len(self.questions()), 1, "one question for each handoff")

    def test_the_agent_says_it_cannot_go_on_and_must_say_why(self) -> None:
        self.prepare()
        self.on()
        self.assertIn("要写原因", self.refused("task", "autorun", "off"))
        self.run_cli("task", "autorun", "off", "--reason", "计划没说用哪张表")
        run = self.run_state()
        self.assertEqual((run["state"], run["stopped"]["why"], run["stopped"]["detail"]), ("off", "agent", "计划没说用哪张表"))
        self.assertNotEqual(self.stop().get("decision"), "block")
        self.assertIn("计划没说用哪张表", self.run_cli("task", "list")["tasks"][0]["waiting"])

    def test_the_person_turns_it_off(self) -> None:
        self.prepare()
        self.on()
        autorun.turn_off(self.root, NAME, interactive=True)
        self.assertEqual(self.run_state()["stopped"]["why"], "person")
        self.assertNotEqual(self.stop().get("decision"), "block")
        with self.assertRaises(CommandError):
            autorun.turn_off(self.root, NAME, interactive=True)

    def test_status(self) -> None:
        self.prepare()
        found = self.run_cli("task", "autorun", "status")
        self.assertEqual((found["autorun"], found["steps_total"], found["cannot_turn_on"]), ("off", 2, []))
        self.on()
        self.stop()
        found = self.run_cli("task", "autorun", "status")
        self.assertEqual((found["autorun"], found["pushed"]), ("on", 1))
        self.assertNotIn("max_steps", found)
        self.assertNotIn("until", found)


class StepFormatTests(AutorunCase):
    def todo(self, text: str) -> None:
        (self.task / "TODO.md").write_text("# TODO\n\n" + text, encoding="utf-8")

    def test_the_marks_and_the_model_of_a_step(self) -> None:
        self.prepare()
        self.todo("- [ ] one\n- [x] two\n- [X] three\n- [?] four (model: claude-opus-5.5)\n- [ ] five (PLAN §2) (model: m-1)\nnot a step\n- [ ] <step>\n")
        found = autorun.steps_of(self.root, TASK)
        self.assertEqual([(s["n"], s["done"], s["parked"], s["text"], s["model"]) for s in found], [
            (1, False, False, "one", ""), (2, True, False, "two", ""), (3, True, False, "three", ""),
            (4, False, True, "four", "claude-opus-5.5"), (5, False, False, "five (PLAN §2)", "m-1"),
        ])
        self.assertEqual([s["n"] for s in autorun.open_steps_of(found)], [1, 5])

    def test_a_parked_step_is_progress_and_not_a_tick(self) -> None:
        self.prepare()
        self.on()
        before = autorun.progress(self.root, TASK, self.data(), autorun.taskreview.summary(self.root, TASK, self.data()))
        self.todo("- [?] 改 a.sql\n- [ ] 写测试说明\n")
        data = self.data()
        after = autorun.progress(self.root, TASK, data, autorun.taskreview.summary(self.root, TASK, data))
        self.assertNotEqual(before, after)
        found = self.run_cli("task", "autorun", "status")
        self.assertEqual((found["steps_done"], found["parked"]), (0, 1))
        self.assertEqual(self.stop().get("decision"), "block")  # the open step is the next
        self.assertEqual(self.run_state()["stalls"], 0)


class QuestionsAndConfigTests(AutorunCase):
    def test_questions(self) -> None:
        self.prepare()
        self.assertEqual(autorun.questions_of(self.root, TASK), [])
        (self.task / "QUESTIONS.md").write_text(
            "# Open questions\n\n- [ ] Q1 (step 4) 来源表是 orders 还是 orders_v2？ | took: none\n- [ ] Q2 (step 7) keep it? | took: kept it\n"
            "- [ ] Q3 (step 5) [held: bash] az devops work-item update --id 123 | took: none\n- [x] Q4 (step 2) 时区？ | took: UTC | answer: UTC，对 | really\n", encoding="utf-8")
        found = autorun.questions_of(self.root, TASK)
        self.assertEqual([item["id"] for item in found], ["Q1", "Q2", "Q3", "Q4"])
        self.assertEqual((found[0]["step"], found[0]["text"], found[0]["took"], found[0]["open"], found[0]["held"]), (4, "来源表是 orders 还是 orders_v2？", "none", True, False))
        self.assertEqual(found[1]["took"], "kept it")
        self.assertTrue(found[2]["held"])
        self.assertEqual((found[3]["n"], found[3]["open"], found[3]["answer"], found[3]["took"]), (4, False, "UTC，对 | really", "UTC"))

    def test_config_of_a_missing_or_bad_file_is_empty(self) -> None:
        self.prepare()
        self.assertEqual(autorun.config_of(self.root, TASK), {})
        path = self.task / ".task" / "autorun.json"
        path.write_text("{not json", encoding="utf-8")
        self.assertEqual(autorun.config_of(self.root, TASK), {})
        path.write_text("[1]", encoding="utf-8")
        self.assertEqual(autorun.config_of(self.root, TASK), {})

    def test_turn_on_with_options_writes_the_config_and_the_run_state(self) -> None:
        self.prepare(todo="# TODO\n\n- [ ] a (model: m-big)\n- [ ] b\n")
        self.on(options={"worker": {"default": "m-mid", "allowed": ["m-mid"]}, "manager_model": {"id": "m-low"}, "compact_percent": 50, "minutes": 90})  # `minutes` is read no more
        found = autorun.config_of(self.root, TASK)
        self.assertEqual(found["worker"], {"default": "m-mid", "allowed": ["m-mid", "m-big"]})
        self.assertEqual((found["schema_version"], found["compact_percent"], found["manager_model"]), (1, 50, {"id": "m-low"}))
        self.assertNotIn("minutes", found)
        self.assertIsNone(found["budget"], "the spend limit is the task's now (test_subagents)")
        run = self.run_state()
        for key, value in {"in_row": 0, "relay_wanted": "", "pit": None, "worker_calls": 0, "calls_since_tick": 0, "errors": 0, "pits": 0, "warnings": []}.items():
            self.assertEqual(run[key], value, key)
        self.assertNotIn("max_denies", run)

    def terminal(self, *words: str) -> Dict[str, Any]:
        """`harness task autorun on ...` as a person types it at a terminal (the parser of the commands, a person behind the keyboard)."""
        from modules.task import commands

        parser = argparse.ArgumentParser()
        commands.register_task(parser.add_subparsers(dest="top"))
        with mock.patch.object(commands, "repo_root", return_value=self.root), mock.patch("core.approval.terminal_person", return_value=True), \
                mock.patch("builtins.input", side_effect=AssertionError("a code was asked")):
            args = parser.parse_args(["task", "autorun", "on", "--task", NAME, "--force", *words])
            return args.handler(args)

    def test_the_terminal_takes_the_three_picks_as_options_and_asks_for_no_code(self) -> None:
        self.prepare()
        self.cost_optimization(False)
        for words in ((), ("--main-model", "m-big"), ("--main-model", "m-big", "--worker-model", "m-mid")):
            with self.assertRaises(CommandError, msg=words) as caught:
                self.terminal(*words)
            self.assertIn("compact_percent", str(caught.exception))
        self.assertFalse(self.data().get("autorun"))
        result = self.terminal("--main-model", "m-big", "--worker-model", "m-mid", "--compact", "60")
        self.assertEqual((result["autorun"], result["picks"]), ("on", {"main_model": "m-big", "worker_model": "m-mid", "compact_percent": 60, "cost_optimization": False}))
        self.assertIsNone(autorun.config_of(self.root, TASK)["budget"], "the spend limit is the task's, nothing is asked about it")

    def test_the_terminal_with_cost_optimization_on_needs_no_option(self) -> None:
        self.prepare()
        self.cost_optimization(True)
        self.assertEqual(self.terminal()["picks"], {"main_model": "auto", "worker_model": "auto", "compact_percent": "auto", "cost_optimization": True})

    def test_the_terminal_refuses_a_compact_percent_out_of_range(self) -> None:
        self.prepare()
        with self.assertRaises(CommandError):
            self.terminal("--compact", "0")
        with self.assertRaises(CommandError):
            self.terminal("--compact", "96")

    def test_the_settings_of_the_policy(self) -> None:
        self.prepare()
        found = autorun.settings(self.root)
        self.assertEqual((found["max_stalls"], found["stop_cap"], found["compact_percent"]), (3, 8, 70))
        for gone in ("minutes", "steps_per_todo"):
            self.assertNotIn(gone, found, "the policy may still hold them: they are not read")
        self.assertEqual(found["relay"], {"grace_seconds": 15, "backoff": [60, 300, 900], "max_errors": 3})
        self.assertNotIn("max_denies", found)
        self.assertNotIn("max_steps", found)


class BudgetTests(AutorunCase):
    def ended(self) -> str:
        autorun.on_stop(self.root, TASK)  # in this process: the spend is patched
        run = self.run_state()
        return run["stopped"]["why"] if run["state"] == "off" else ""

    def test_a_spend_that_reached_the_limit_stops_the_run(self) -> None:
        from unittest import mock

        self.prepare()
        self.on()
        self.own_budget(100)
        with mock.patch.object(autorun, "credits_spent", return_value=100.0):
            self.assertEqual(self.ended(), "budget")

    def test_the_credits_limit_of_the_task_stops_it_the_same_way(self) -> None:
        from unittest import mock

        from modules.task import subagents

        self.prepare()
        self.on()
        with mock.patch.object(subagents, "over", return_value=(100.0, 100)):
            self.assertEqual(self.ended(), "budget")

    def test_an_unreadable_spend_or_no_limit_never_stops_it(self) -> None:
        from unittest import mock

        self.prepare()
        self.on()
        self.own_budget(100)
        with mock.patch.object(autorun, "credits_spent", return_value=None):
            self.assertEqual(self.ended(), "")
        self.assertEqual(self.run_state()["state"], "on")
        autorun.turn_off(self.root, NAME, interactive=True)
        self.on()
        with mock.patch.object(autorun, "credits_spent", return_value=10 ** 9):
            self.assertEqual(self.ended(), "")

    def test_the_stop_reasons_have_texts_and_denied_is_gone(self) -> None:
        from core import messages

        for why in autorun.REASONS:  # the old words are kept to read old records
            for language in ("en", "zh"):
                self.assertIn(f"autorun.why.{why}", messages.table(language))
        self.assertNotIn("autorun.why.denied", messages.table("en"))
        self.assertEqual(autorun.STOPS, ("done", "budget", "integrity", "person", "agent", "error", "blocked"))
        for old in ("denied", *autorun.OLD_REASONS):  # a new stop may use none of them
            with self.assertRaises(ValueError):
                autorun.stop_in({"autorun": {}, "events": [], "round": 1}, old)


class StopHookLayerTests(AutorunCase):
    """`on_stop` is called here with stop_hook_active: the hook handler passes it on in a later step."""

    def push(self, active: bool) -> Optional[str]:
        return autorun.on_stop(self.root, TASK, active)

    def test_the_ninth_stop_is_not_blocked_and_the_run_stays_on(self) -> None:
        self.prepare()
        self.on()
        self.change(max_stalls=100)
        for number in range(1, 9):
            self.assertTrue(self.push(number > 1), number)
        self.assertEqual(self.run_state()["in_row"], 8)
        self.assertIsNone(self.push(True))
        run = self.run_state()
        self.assertEqual(run["state"], "on")
        self.assertTrue(run["relay_wanted"])
        self.assertEqual((run["steps"], run["in_row"]), (8, 8))

    def test_a_stop_that_is_not_the_answer_to_a_block_starts_the_count_again(self) -> None:
        self.prepare()
        self.on()
        self.change(max_stalls=100)
        self.push(False)
        self.push(True)
        self.assertEqual(self.run_state()["in_row"], 2)
        self.push(False)
        self.assertEqual(self.run_state()["in_row"], 1)  # cleared, then this block counted

    def test_a_pit_lets_the_stop_through_and_counts_no_stall(self) -> None:
        self.prepare()
        self.on()
        self.change(pit={"why": "compact", "at": "2026-01-01T00:00:00+00:00"})
        for _ in range(5):
            self.assertIsNone(self.push(False))
        run = self.run_state()
        self.assertEqual((run["state"], run["stalls"], run["steps"]), ("on", 0, 0))

    def test_in_row_step(self) -> None:
        data = {"autorun": {"in_row": 3}}
        self.assertEqual(autorun.in_row_step(data, True), 3)
        self.assertEqual(autorun.in_row_step(data, False), 0)

    def change(self, **fields: Any) -> None:
        path = self.task / ".task" / "task.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["autorun"].update(fields)
        path.write_text(json.dumps(data), encoding="utf-8")


class NextTextOrderTests(AutorunCase):
    def text(self) -> str:
        data = self.data()
        return autorun.next_text(self.root, TASK, data, autorun.taskreview.summary(self.root, TASK, data))

    def test_open_step_then_review_then_parked_and_open_questions_are_no_push(self) -> None:
        self.prepare(todo="# TODO\n\n- [x] a\n- [?] b\n- [ ] c\n")
        self.dev("notes.md", "v1\n")
        (self.task / "QUESTIONS.md").write_text("# Open questions\n\n- [ ] Q1 (step 2) which? | took: none\n- [ ] Q2 (step 1) sure? | took: yes\n", encoding="utf-8")
        self.assertIn("「c」", self.text())  # an open step comes first
        (self.task / "TODO.md").write_text("# TODO\n\n- [x] a\n- [?] b\n- [x] c\n", encoding="utf-8")
        self.assertNotIn("review start", self.text(), "a parked step: the whole check waits")
        data = self.data()
        info = autorun.taskreview.summary(self.root, TASK, data)
        self.assertTrue(autorun.waiting(self.root, TASK, data, info), "nothing can move and questions are open: the run waits for the answers")
        self.assertNotIn("Q1", self.text(), "the agent is not pushed to ask them in the chat")
        (self.task / "QUESTIONS.md").write_text("# Open questions\n\n- [x] Q1 (step 2) which? | took: none | answer: orders\n", encoding="utf-8")
        self.assertFalse(autorun.waiting(self.root, TASK, data, info))
        self.assertIn("[?]", self.text())  # parked, answered: back to `[ ]`
        (self.task / "TODO.md").write_text("# TODO\n\n- [x] a\n- [x] b\n- [x] c\n", encoding="utf-8")
        self.assertTrue(self.text().startswith(autorun.say("autorun.next.review", next="", after=3)[:8]), "every step is done: the whole check is due")
        self.pass_review()
        self.assertEqual(self.text(), "")


class CheckpointBarrierTests(AutorunCase):
    """A checkpoint is a barrier: when every step up to it is done or parked the agent is pushed to check it, and no step after it is handed out or called before it has passed."""

    TODO = "# TODO\n\n- [ ] load the rows [check]\n- [ ] clean the rows\n- [ ] write the note\n"

    def text(self) -> str:
        data = self.data()
        return autorun.next_text(self.root, TASK, data, autorun.taskreview.summary(self.root, TASK, data))

    def todo(self, *marks: str) -> None:
        lines = [("- [%s] " % mark) + text for mark, text in zip(marks, ("load the rows [check]", "clean the rows", "write the note"))]
        (self.task / "TODO.md").write_text("# TODO\n\n" + "\n".join(lines) + "\n", encoding="utf-8")

    def test_steps_up_to_the_checkpoint_are_handed_out_then_the_check_comes_first(self) -> None:
        self.prepare(todo=self.TODO)
        self.dev("notes.md", "v1\n")
        self.assertIn("「load the rows」", self.text())
        self.todo("x", " ", " ")
        text = self.text()
        self.assertNotIn("「clean the rows」", text, "the step after the checkpoint waits for it")
        self.assertIn(autorun.say("autorun.next.checkpoint", after=1, next=autorun.taskreview.checkpoint_next(self.root, TASK, self.data(), autorun.taskreview.current(autorun.taskreview.checkpoints(self.root, TASK, self.data()))), task=TASK), text)
        self.assertIn("review start --checkpoint 1", text)
        self.pass_review()  # the default is the checkpoint that is checked now
        self.assertEqual(self.data()["review"]["rounds"][0]["checkpoint"], 1)
        self.assertIn("「clean the rows」", self.text())

    def test_a_checkpoint_with_only_parked_steps_is_waiting_and_does_not_hold_the_barrier_back(self) -> None:
        self.prepare(todo=self.TODO)
        self.dev("notes.md", "v1\n")
        self.todo("?", " ", " ")
        text = self.text()
        self.assertNotIn("--checkpoint", text, "a checkpoint whose segment is all parked is waiting: it is no barrier")
        self.assertIn("「clean the rows」", text)

    def test_every_step_done_with_an_earlier_checkpoint_unpassed_checks_that_one_before_the_last(self) -> None:
        self.prepare(todo=self.TODO)
        self.dev("notes.md", "v1\n")
        self.todo("x", "x", "x")
        text = self.text()
        self.assertIn("review start --checkpoint 1", text)
        self.pass_review()
        text = self.text()
        self.assertIn("独立检查还没通过", text, "the last checkpoint is today's final check")
        self.assertNotIn("--checkpoint", text)
        self.pass_review()
        self.assertEqual(self.text(), "")

    def test_the_checks_off_make_the_checkpoints_self_checks_and_the_run_is_done_only_after_them(self) -> None:
        self.prepare(review=False, todo=self.TODO)
        self.on()
        self.todo("x", " ", " ")
        self.assertIn("review self", self.text())
        self.run_cli("task", "review", "self", "--verdict", "PASS", "--note", "the rows load")
        self.assertIn("「clean the rows」", self.text())
        self.todo("x", "x", "x")
        self.assertIn("review self", self.text(), "the last checkpoint is a self-check too")
        self.run_cli("task", "review", "self", "--verdict", "PASS", "--note", "the note matches")
        self.assertEqual(self.text(), "")

    def test_a_worker_call_for_a_step_after_an_unpassed_checkpoint_is_refused_and_named(self) -> None:
        self.prepare(todo=self.TODO)
        self.on(options={"worker": {"default": "m-mid"}})
        self.todo("x", " ", " ")
        refused = autorun.on_subagent_call(self.root, TASK, {"model": "m-mid", "prompt": "clean the rows: do step 2"})
        self.assertIsNotNone(refused)
        self.assertIn("第 2 步", refused)
        self.assertIn("第 1 步后的检查点", refused)
        self.assertIn("review start --checkpoint 1", refused)
        self.assertEqual(self.run_state().get("worker_calls", 0), 0, "a refused call is not counted")
        self.assertEqual(self.run_state()["state"], "on", "a barrier ends nothing")
        self.assertIsNone(autorun.on_subagent_call(self.root, TASK, {"model": "m-mid", "prompt": "load the rows again"}), "a step before the checkpoint is called as before")
        autorun.ledger_end(self.root, TASK)
        self.dev("notes.md", "v1\n")
        self.pass_review()
        self.assertIsNone(autorun.on_subagent_call(self.root, TASK, {"model": "m-mid", "prompt": "clean the rows: do step 2"}))

    def test_the_whole_self_check_waits_while_a_step_is_parked(self) -> None:  # (autorun fence) a real run judged the parked step, failed it and used up the checks; now the whole check does not open
        self.prepare(review=False, todo=self.TODO)
        self.on()
        self.todo("x", "x", "?")
        self.run_cli("task", "review", "self", "--verdict", "PASS", "--note", "the rows load")
        text = self.text()
        self.assertNotIn("review self", text)
        self.assertIn(autorun.say("autorun.next.parked", task=TASK, steps="3"), text)
        self.todo("x", "x", "x")
        self.assertIn("review self", self.text())

    def test_a_worker_call_for_a_parked_step_is_refused(self) -> None:  # (autorun fence) the worker sent back to a parked step met the same refusal again
        self.prepare(todo=self.TODO)
        self.on(options={"worker": {"default": "m-mid"}})
        self.todo("?", " ", " ")
        refused = autorun.on_subagent_call(self.root, TASK, {"model": "m-mid", "prompt": "- [?] load the rows [check]"})
        self.assertEqual(refused, autorun.say("autorun.deny.parked", step=1))
        self.assertEqual(self.run_state().get("worker_calls", 0), 0, "a refused call is not counted")
        self.todo(" ", " ", " ")
        self.assertIsNone(autorun.on_subagent_call(self.root, TASK, {"model": "m-mid", "prompt": "load the rows [check]"}), "opened again, it is called as before")

    def test_an_earlier_checkpoint_with_its_checks_used_up_is_no_stop_and_no_barrier(self) -> None:
        """`review` is not a stop reason any more: `fact_reason` says nothing, the checkpoint is parked (`park_checkpoints`) and the steps after it are handed out."""
        self.prepare(todo=self.TODO)
        self.on()
        self.todo("x", " ", " ")
        self.dev("notes.md", "v1\n")
        for _ in range(3):
            self.run_cli("task", "review", "start", *self.start_args())
            autorun.taskreview.record(self.root, TASK, "VERDICT: FAIL\n- REQ.md:1 the rows are wrong | 依据：REQ.md:1")
        data = self.data()
        info = autorun.taskreview.summary(self.root, TASK, data)
        self.assertEqual(info["checks_used"], 0, "the last checkpoint has used nothing")
        self.assertEqual(autorun.fact_reason(self.root, TASK, data, info), "")
        refused = autorun.on_subagent_call(self.root, TASK, {"model": "m-mid", "prompt": "clean the rows: do step 2"})
        self.assertIsNone(refused, "a worker call parks the used-up checkpoint and the barrier falls")
        self.assertEqual(self.data()["review"]["parked_at"], [1])
        self.assertEqual(self.run_state()["state"], "on")


class StepScopeTests(AutorunCase):
    def test_files_and_model_notes_are_cut_from_the_step_in_either_order(self) -> None:
        todo = (
            "# TODO\n\n- [ ] plain step\n- [ ] only model (model: m-a)\n- [ ] only files (files: DEV/a.sql, sub/b.md)\n"
            "- [ ] both (files: ./DEV/c.sql,DEV\\d.sql, DEV/c.sql) (model: m-b)\n- [x] other way (model: m-c) (files: x.md)\n- [?] empty (files: )\n"
        )
        self.prepare(todo=todo)
        steps = autorun.steps_of(self.root, TASK)
        self.assertEqual([(step["text"], step["model"], step["files"]) for step in steps], [
            ("plain step", "", []), ("only model", "m-a", []), ("only files", "", ["DEV/a.sql", "sub/b.md"]),
            ("both", "m-b", ["DEV/c.sql", "DEV/d.sql"]), ("other way", "m-c", ["x.md"]), ("empty", "", []),
        ])
        self.assertEqual([step["n"] for step in steps], [1, 2, 3, 4, 5, 6])
        self.assertEqual([step["done"] for step in steps][3:5], [False, True])

    def test_the_now_mark_of_the_template_does_not_hide_the_notes_before_it(self) -> None:  # the TODO template asks for `<- now` at the end of the line; `(files: ...)` and `(model: ...)` were read only at the very end
        todo = "# TODO\n\n- [x] one (files: DEV/a.sql)\n- [ ] two (model: m-a) (files: DEV/b.sql) [check] <- now\n- [ ] three (files: DEV/c.sql) ← 现在\n- [ ] four <-- NOW\n"
        self.prepare(todo=todo)
        steps = autorun.steps_of(self.root, TASK)
        self.assertEqual([(step["text"], step["model"], step["files"], step["check"]) for step in steps], [
            ("one", "", ["DEV/a.sql"], False), ("two", "m-a", ["DEV/b.sql"], True), ("three", "", ["DEV/c.sql"], False), ("four", "", [], True),
        ])
        self.assertEqual(autorun.step_for(self.root, TASK, "- [ ] two (model: m-a) (files: DEV/b.sql) [check] <- now\ntask: x")["n"], 2)  # the line copied whole, mark and all, still finds its step

    def test_a_check_mark_is_cut_from_the_step_wherever_it_stands_and_the_last_step_always_has_one(self) -> None:
        todo = (
            "# TODO\n\n- [ ] load rows [check]\n- [ ] [check] first word\n- [ ] middle [CHECK] here (files: a.sql) (model: m-a)\n- [x] done one (files: b.sql) [check] (model: m-b)\n"
            "- [ ] plain\n- [ ] [check]\n- [?] last, no mark\n"
        )
        self.prepare(todo=todo)
        steps = autorun.steps_of(self.root, TASK)
        self.assertEqual([(step["n"], step["text"], step["check"]) for step in steps], [
            (1, "load rows", True), (2, "first word", True), (3, "middle here", True), (4, "done one", True), (5, "plain", False), (6, "last, no mark", True),
        ])
        self.assertEqual((steps[2]["files"], steps[2]["model"], steps[3]["files"], steps[3]["model"]), (["a.sql"], "m-a", ["b.sql"], "m-b"))

    def test_a_call_is_matched_to_its_whole_step_line_not_to_a_step_that_starts_alike(self) -> None:  # W4-10: four steps with the same first 60+ characters all became step 1
        lines = ["- [ ] Add the NULL-id header comment and `WHERE r.id IS NOT NULL` to dbo.usp_load_returns_%s.sql (PLAN §How) (files: DEV/shop_dw/dbo/dbo.usp_load_returns_%s.sql)" % (name, name)
                 for name in ("request", "refund", "reason", "item")]
        lines += ["- [ ] Change A [check]", "- [ ] Change A and B (model: m-x)"]
        self.prepare(todo="# TODO\n\n" + "\n".join(lines) + "\n")
        found = [autorun.step_for(self.root, TASK, line + "\n\n" + TASK) for line in lines]  # the line copied unchanged from TODO.md, then the task path (the skill)
        self.assertEqual([step["n"] if step else None for step in found], [1, 2, 3, 4, 5, 6])  # "Change A" is the start of step 6 too: the longer one wins
        self.assertEqual(found[0]["files"], ["DEV/shop_dw/dbo/dbo.usp_load_returns_request.sql"])

    def test_an_old_plan_with_no_check_mark_has_the_last_step_marked_and_an_empty_plan_none(self) -> None:
        self.prepare(todo="# TODO\n\n- [ ] a\n- [ ] b\n- [ ] c\n")
        self.assertEqual([step["check"] for step in autorun.steps_of(self.root, TASK)], [False, False, True])
        self.prepare(todo="# TODO\n\n<nothing yet>\n")
        self.assertEqual(autorun.steps_of(self.root, TASK), [])

    def test_the_models_of_the_steps_are_still_the_allowed_workers(self) -> None:
        self.prepare(todo="# TODO\n\n- [ ] a (files: DEV/a.sql) (model: m-x)\n")
        self.on(options={"worker": {"default": "m-mid"}})
        self.assertEqual(autorun.config_of(self.root, TASK)["worker"]["allowed"], ["m-mid", "m-x"])


class WorkerCallTests(AutorunCase):
    OPTIONS = {"worker": {"default": "m-mid", "allowed": ["m-mid", "m-big"]}}

    def call(self, **tool_input: Any) -> Optional[str]:
        """A worker call after the one before has ended (one worker at a time: `test_one_worker_at_a_time`)."""
        autorun.ledger_end(self.root, TASK)
        return autorun.on_subagent_call(self.root, TASK, tool_input)

    def test_one_worker_at_a_time(self) -> None:
        """2026-12-01, a real run: the scheduler called two workers at once, and the run ledger gave the second one's files and Credits to the wrong call. With the default (workers 1) a second call
        while one runs is refused (not counted, the step is not parked); only the end of that worker (its Stop, its SubagentStop, or the return of a call that ran inside) lets the next one through."""
        self.prepare()
        self.on(options=self.OPTIONS)
        self.assertIsNone(autorun.on_subagent_call(self.root, TASK, {"model": "m-mid", "prompt": "step one"}, "toolu_one"))
        busy = autorun.on_subagent_call(self.root, TASK, {"model": "m-mid", "prompt": "step one"}, "toolu_two")
        self.assertEqual(busy, autorun.say("autorun.deny.busy"))
        run = self.run_state()
        self.assertEqual((run["worker_calls"], run["calls_since_tick"], autorun.workers_for(self.data()), run["state"]), (1, 1, 1, "on"))
        self.assertEqual([(key, call["n"], call["kind"]) for key, call in run["calls"].items()], [("toolu_one", 1, "worker")])
        self.stop()  # the scheduler's turn ends: on the CLI the worker runs on, so its slot is not freed
        self.assertEqual(list(self.run_state()["calls"]), ["toolu_one"])
        autorun.ledger_end(self.root, TASK)
        self.assertEqual(self.run_state()["calls"], {})
        self.assertIsNone(autorun.on_subagent_call(self.root, TASK, {"model": "m-mid"}))

    def test_a_run_begun_with_worker_open_is_read_as_one_call(self) -> None:
        """A run that was on before the calls were kept holds `worker_open`: it is one call, it holds the slot, and the end of the worker frees it."""
        self.prepare()
        self.on(options=self.OPTIONS)
        data = json.loads((self.task / ".task" / "task.json").read_text(encoding="utf-8"))
        data["autorun"]["worker_open"] = {"call": 4, "at": autorun.utc_now()}
        data["autorun"].pop("calls")
        data["autorun"]["worker_calls"] = 4
        (self.task / ".task" / "task.json").write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(autorun.on_subagent_call(self.root, TASK, {"model": "m-mid"}), autorun.say("autorun.deny.busy"))
        self.assertNotIn("worker_open", self.run_state())
        self.assertEqual([call["n"] for call in self.run_state()["calls"].values()], [4])
        autorun.ledger_end(self.root, TASK)
        self.assertIsNone(autorun.on_subagent_call(self.root, TASK, {"model": "m-mid"}))

    def set_workers(self, workers: int) -> None:
        subagents.set_by_person(self.root, NAME, workers=workers, interactive=True)

    def test_workers_lets_that_many_workers_run_and_refuses_the_next(self) -> None:
        self.prepare()
        self.set_workers(2)
        self.on(options=self.OPTIONS)
        self.assertNotIn("parallel", self.run_state())
        self.assertNotIn("parallel", autorun.config_of(self.root, TASK))
        self.assertIsNone(autorun.on_subagent_call(self.root, TASK, {"model": "m-mid", "prompt": "a"}, "toolu_a"))
        self.assertIsNone(autorun.on_subagent_call(self.root, TASK, {"model": "m-mid", "prompt": "b"}, "toolu_b"))
        busy = autorun.on_subagent_call(self.root, TASK, {"model": "m-mid", "prompt": "c"}, "toolu_c")
        self.assertEqual(busy, autorun.say("autorun.deny.busy_parallel", open=2, max=2))
        self.assertEqual(sorted(self.run_state()["calls"]), ["toolu_a", "toolu_b"])
        self.assertEqual(autorun.status(self.root, TASK)["running"], 2)

    def test_a_run_begun_with_parallel_reads_it_as_workers(self) -> None:
        self.prepare()
        self.on(options=self.OPTIONS)
        data = json.loads((self.task / ".task" / "task.json").read_text(encoding="utf-8"))
        data["autorun"]["parallel"] = 2
        (self.task / ".task" / "task.json").write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(autorun.workers_for(self.data()), 2)
        self.assertIsNone(autorun.on_subagent_call(self.root, TASK, {"model": "m-mid", "prompt": "a"}, "toolu_a"))
        self.assertIsNone(autorun.on_subagent_call(self.root, TASK, {"model": "m-mid", "prompt": "b"}, "toolu_b"))
        self.assertEqual(autorun.on_subagent_call(self.root, TASK, {"model": "m-mid", "prompt": "c"}, "toolu_c"), autorun.say("autorun.deny.busy_parallel", open=2, max=2))

    def test_the_cli_has_no_parallel_flag(self) -> None:
        from modules.task import commands

        parser = argparse.ArgumentParser()
        commands.register_task(parser.add_subparsers())
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parser.parse_args(["task", "autorun", "on", "--parallel", "2"])
        self.assertTrue(parser.parse_args(["task", "autorun", "on"]).person_only)

    def test_calls_that_run_without_autorun_go_on_when_it_is_switched_on(self) -> None:
        self.prepare()
        self.set_workers(2)
        self.assertIsNone(autorun.on_subagent_call(self.root, TASK, {"prompt": "a"}, "toolu_a"))
        self.on(options=self.OPTIONS)
        run = self.run_state()
        self.assertEqual((list(run["calls"]), run["worker_calls"]), (["toolu_a"], 1))
        self.assertIsNone(autorun.on_subagent_call(self.root, TASK, {"model": "m-mid", "prompt": "b"}, "toolu_b"))
        self.assertEqual(sorted(call["n"] for call in self.run_state()["calls"].values()), [1, 2])

    def test_a_call_open_too_long_is_lost_and_frees_its_slot(self) -> None:
        self.prepare()
        self.on(options=self.OPTIONS)
        self.assertIsNone(autorun.on_subagent_call(self.root, TASK, {"model": "m-mid", "prompt": "a"}, "toolu_a"))
        autorun.ledger_start(self.root, TASK, {"prompt": "a"}, "s", 1, "toolu_a")
        data = json.loads((self.task / ".task" / "task.json").read_text(encoding="utf-8"))
        data["autorun"]["calls"]["toolu_a"]["at"] = (datetime.now(timezone.utc) - timedelta(minutes=45)).isoformat()
        (self.task / ".task" / "task.json").write_text(json.dumps(data), encoding="utf-8")
        self.assertIsNone(autorun.on_subagent_call(self.root, TASK, {"model": "m-mid", "prompt": "b"}, "toolu_b"))
        ends = [row for row in autorun.ledger_read(self.root, TASK) if row["event"] == "end"]
        self.assertEqual([(row["call"], row["result"]) for row in ends], [(1, "lost")])
        self.assertEqual(list(self.run_state()["calls"]), ["toolu_b"])

    def test_1_not_on(self) -> None:
        self.prepare()
        self.assertEqual(self.call(model="m-mid"), autorun.say("subagents.deny.off"))

    def test_2_a_fact_ends_the_run(self) -> None:
        self.prepare()
        self.on(options=self.OPTIONS)
        self.write_plan("# 另一份计划\n")
        self.assertIn("运行结束", self.call(model="m-mid"))
        run = self.run_state()
        self.assertEqual((run["state"], run["stopped"]["why"]), ("off", "integrity"))

    def test_3_a_pit_asks_for_the_end_of_the_turn(self) -> None:
        self.prepare()
        self.on(options=self.OPTIONS)
        StopHookLayerTests.change(self, pit={"why": "compact", "at": "x"})  # type: ignore[arg-type]
        self.assertIn("结束这个回合", self.call(model="m-mid"))
        self.assertEqual(self.run_state()["state"], "on")

    def test_4_the_model_must_be_allowed_and_one_left_out_is_put_in(self) -> None:
        self.prepare()
        self.on(options=self.OPTIONS)
        self.assertIn("m-mid, m-big", self.call(model="m-other"))
        self.assertIsNone(self.call(model="m-big"))
        self.assertEqual(self.run_state()["worker_calls"], 1)
        placed: Dict[str, Any] = {}
        autorun.ledger_end(self.root, TASK)
        self.assertIsNone(autorun.on_subagent_call(self.root, TASK, {"prompt": "x"}, "", placed))
        self.assertEqual(placed["model"], "m-mid", "no model named: the person's default is put in, never a refusal")

    def test_a_worker_pick_of_auto_lets_any_worker_model_through(self) -> None:
        self.prepare(todo="# TODO\n\n- [ ] a (model: m-big)\n- [ ] b\n")
        self.cost_optimization(True)
        self.on()
        self.assertEqual(autorun.config_of(self.root, TASK)["worker"], {"default": "auto", "allowed": []})
        self.assertIsNone(self.call(model="m-anything"), "the model routing picks it: nothing is checked here")
        self.assertIsNone(self.call(), "and no default has to be passed")

    PICKED_TODO = "# TODO\n\n- [ ] 改 a.sql (files: DEV/a.sql)\n- [ ] 读日志\n- [ ] 难的一步 (model: claude-opus-5.5) (files: DEV/b.sql)\n"

    def picked_run(self, level: int = 0, review: int = 1, todo: str = PICKED_TODO) -> Dict[str, Any]:
        """A run started with every pick `auto`, and the picks the routing made (`subpick.picks`, as the board stores them at the start)."""
        from modules.task import subpick
        from test_thinklevel import facts

        self.prepare(todo=todo)
        self.cost_optimization(True)
        found = subpick.picks(level, facts(), thinkfacts.rules(self.root), review, 200000, None)
        self.on(options={"picked": found})
        self.assertEqual(autorun.config_of(self.root, TASK)["picked"], found)
        self.assertEqual(autorun.status(self.root, TASK)["picked"], found)  # the Subagents window shows what was picked and why
        return found

    def test_with_picks_made_a_worker_runs_on_the_pick_for_its_step(self) -> None:
        self.picked_run()
        self.assertEqual(self.call(prompt="改 a.sql", model="claude-opus-5.5"), autorun.say("autorun.deny.model", model="claude-opus-5.5", allowed="claude-sonnet-5.5"))
        self.assertIsNone(self.call(prompt="改 a.sql", model="Claude Sonnet 5.5 (copilot)"))
        # 1.9.7 (the person's real task): a step with no `(files: ...)` is not taken for one that only reads; it runs on the worker pick, and the light model is refused
        self.assertEqual(self.call(prompt="读日志", model="claude-haiku-5.5"), autorun.say("autorun.deny.model", model="claude-haiku-5.5", allowed="claude-sonnet-5.5"))
        self.assertIsNone(self.call(prompt="读日志", model="claude-sonnet-5.5"))
        self.assertIsNone(self.call(prompt="难的一步", model="claude-opus-5.5"))  # the plan marked it hard, within the highest level

    def test_with_picks_made_a_call_with_no_model_runs_on_the_pick_for_its_step(self) -> None:
        """2026-12-18: three real runs of five named no model at their first worker call and were refused once. Now the pick is put in (the hook gives it to Copilot as `modifiedArgs`)."""
        self.picked_run()
        placed: Dict[str, Any] = {}
        self.assertIsNone(autorun.on_subagent_call(self.root, TASK, {"prompt": "改 a.sql"}, "", placed))
        self.assertEqual(placed["model"], "claude-sonnet-5.5")
        self.assertEqual(autorun.calls_of(self.run_state())[placed["key"]]["model"], "claude-sonnet-5.5", "the run's record of the call has it too")
        autorun.ledger_end(self.root, TASK)  # the call before has ended (one worker at a time)
        placed = {}
        self.assertIsNone(autorun.on_subagent_call(self.root, TASK, {"prompt": "难的一步"}, "", placed))
        self.assertEqual(placed["model"], "claude-opus-5.5", "the step's own model, within the highest level")

    def test_a_reviewer_of_a_picked_run_is_never_below_its_workers(self) -> None:
        self.picked_run()
        data = task_ops.read(self.root, TASK)
        filled: Dict[str, Any] = {}
        self.assertIsNone(autorun.reviewer_refusal(self.root, TASK, data, {}, filled))
        self.assertEqual(filled, {"model": "claude-opus-5.5"})  # 1.9.6 (Q10): the reviewer is the strong model, whatever the workers ran on; with no model named it is put in
        self.assertEqual(autorun.reviewer_refusal(self.root, TASK, data, {"model": "claude-sonnet-5.5"}, {}), autorun.say("autorun.deny.reviewer_model", model="claude-sonnet-5.5", wanted="claude-opus-5.5"))
        self.assertIsNone(autorun.reviewer_refusal(self.root, TASK, data, {"model": "claude-opus-5.5"}, {}))
        self.assertIsNone(self.call(prompt="难的一步", model="claude-opus-5.5"))
        autorun.ledger_start(self.root, TASK, {"prompt": "难的一步", "model": "claude-opus-5.5"})  # what the hook writes when it lets the call through
        data = task_ops.read(self.root, TASK)
        self.assertEqual(autorun.reviewer_refusal(self.root, TASK, data, {"model": "claude-sonnet-5.5"}, {}), autorun.say("autorun.deny.reviewer_model", model="claude-sonnet-5.5", wanted="claude-opus-5.5"))
        self.assertIsNone(autorun.reviewer_refusal(self.root, TASK, data, {"model": "claude-opus-5.5"}, {}))
        autorun.turn_off(self.root, NAME, "", interactive=True)
        self.assertIsNone(autorun.reviewer_refusal(self.root, TASK, task_ops.read(self.root, TASK), {"model": "claude-haiku-5.5"}, {}))  # no run: nothing to hold it to

    def push_text(self) -> str:
        data = self.data()
        return autorun.next_text(self.root, TASK, data, autorun.taskreview.summary(self.root, TASK, data))

    def test_the_push_names_the_model_of_the_step_so_the_first_call_is_not_refused(self) -> None:
        from modules.task import subpick

        found = self.picked_run()
        held = autorun.subpick_rules(self.root)
        steps = autorun.steps_of(self.root, TASK)
        wanted = subpick.for_step(found, steps[0], held)["model"]
        self.assertEqual(wanted, "claude-sonnet-5.5")
        self.assertTrue(self.push_text().endswith(autorun.say("autorun.next.model", model=wanted)))
        self.assertIsNone(self.call(prompt="改 a.sql", model=wanted), "the model the push named is the one the call passes")
        (self.task / "TODO.md").write_text(self.PICKED_TODO.replace("- [ ] 改", "- [x] 改"), encoding="utf-8")
        reads = subpick.for_step(found, autorun.steps_of(self.root, TASK)[1], held)["model"]  # 1.9.7: a step with no files gets the worker pick too
        self.assertEqual(reads, "claude-sonnet-5.5")
        self.assertIn(autorun.say("autorun.next.model", model=reads), self.push_text())
        self.assertIsNone(self.call(prompt="读日志", model=reads))

    def test_the_push_at_a_checkpoint_names_the_model_the_reviewer_needs(self) -> None:
        from modules.task import subpick

        todo = "# TODO\n\n- [ ] 难的一步 (model: claude-opus-5.5) (files: DEV/b.sql) [check]\n- [ ] 读日志\n"
        found = self.picked_run(todo=todo)
        self.dev("notes.md", "v1\n")
        self.assertIsNone(self.call(prompt="难的一步", model="claude-opus-5.5"))
        autorun.ledger_start(self.root, TASK, {"prompt": "难的一步", "model": "claude-opus-5.5"})
        (self.task / "TODO.md").write_text(todo.replace("- [ ] 难", "- [x] 难"), encoding="utf-8")
        data = self.data()
        wanted = subpick.reviewer(found, autorun.workers_ran(self.root, TASK, data), autorun.subpick_rules(self.root))["model"]
        self.assertEqual(wanted, "claude-opus-5.5", "raised to the strongest worker of this run")
        text = self.push_text()
        self.assertIn("review start --checkpoint 1", text)
        self.assertTrue(text.endswith(autorun.say("autorun.next.reviewer_model", model=wanted)))
        self.assertNotIn(autorun.say("autorun.next.model", model=wanted), text, "a checkpoint names the reviewer, not a worker")
        self.assertIsNone(autorun.reviewer_refusal(self.root, TASK, data, {"model": wanted}, {}), "the model the push named passes")

    def test_the_push_says_the_persons_own_worker_default_and_nothing_when_no_model_is_known(self) -> None:
        self.prepare(todo="# TODO\n\n- [ ] a step\n")
        self.on(options=self.OPTIONS)
        self.assertTrue(self.push_text().endswith(autorun.say("autorun.next.model", model="m-mid")))
        autorun.turn_off(self.root, TASK, interactive=True)  # a run that is on is not started again
        self.prepare(todo="# TODO\n\n- [ ] a hard step (model: m-big)\n- [ ] a step\n")
        self.on(options=self.OPTIONS)
        self.assertTrue(self.push_text().endswith(autorun.say("autorun.next.model", model="m-big")), "the step's own model wins over the worker default")
        self.assertIsNone(self.call(prompt="a hard step", model="m-big"))
        (self.task / "TODO.md").write_text("# TODO\n\n- [x] a hard step (model: m-big)\n- [ ] a step\n", encoding="utf-8")
        self.assertTrue(self.push_text().endswith(autorun.say("autorun.next.model", model="m-mid")), "a step with no model of its own: the default")
        autorun.turn_off(self.root, TASK, interactive=True)
        self.prepare(todo="# TODO\n\n- [ ] a step\n")
        self.cost_optimization(True)
        self.on()  # `auto` and no picks (a run started from the terminal)
        self.assertTrue(self.push_text().endswith(autorun.say("autorun.next.step", step="a step", left=1, task=TASK)))

    def test_a_run_whose_models_the_person_picked_is_not_held_to_a_pick(self) -> None:
        self.prepare()
        self.on(options=self.OPTIONS)
        self.assertIsNone(autorun.reviewer_refusal(self.root, TASK, task_ops.read(self.root, TASK), {"model": "m-small"}, {}))
        self.assertNotIn("picked", autorun.config_of(self.root, TASK))
        self.assertIsNone(autorun.status(self.root, TASK)["picked"])

    def test_the_run_compacts_at_the_picked_percent(self) -> None:
        from modules.task import autorun_relay

        found = self.picked_run()
        self.assertEqual(autorun_relay.percent_of_run(self.root, TASK), found["compact_percent"])
        made = autorun.config_of(self.root, TASK)
        made["picked"]["compact_percent"] = None  # the window was not known at the start
        (self.task / ".task" / "autorun.json").write_text(json.dumps(made), encoding="utf-8")
        self.assertEqual(autorun_relay.percent_of_run(self.root, TASK), autorun.settings(self.root)["compact_percent"])  # the policy's percent, not 0 (never)
        made.pop("picked")
        (self.task / ".task" / "autorun.json").write_text(json.dumps(made), encoding="utf-8")
        self.assertEqual(autorun_relay.percent_of_run(self.root, TASK), autorun.settings(self.root)["compact_percent"])
        made["compact_percent"] = 40
        (self.task / ".task" / "autorun.json").write_text(json.dumps(made), encoding="utf-8")
        self.assertEqual(autorun_relay.percent_of_run(self.root, TASK), 40)

    def test_no_config_means_no_model_check(self) -> None:
        self.prepare()
        self.on()
        (self.task / ".task" / "autorun.json").unlink()
        self.assertIsNone(self.call())

    def test_5_no_progress_in_a_row_is_refused_and_a_tick_clears_it(self) -> None:
        self.prepare()
        self.on(options=self.OPTIONS)
        for _ in range(3):
            self.assertIsNone(self.call(model="m-mid"))
        refused = self.call(model="m-mid") or ""
        for part in autorun.say("autorun.deny.stalled", task="\0").split("\0"):  # the stall refusal, whatever the task path (it no longer tells the agent to park: the harness does)
            self.assertIn(part, refused)
        run = self.run_state()
        self.assertEqual((run["worker_calls"], run["calls_since_tick"], run["state"]), (3, 3, "on"))
        self.tick(1)
        self.assertIsNone(self.call(model="m-mid"))
        self.assertEqual(self.run_state()["calls_since_tick"], 1)

    def test_6_bookkeeping_does_not_disturb_the_stop_stalls(self) -> None:
        self.prepare()
        self.on(options=self.OPTIONS)
        self.call(model="m-mid")
        self.stop()
        self.stop()
        self.assertEqual(self.run_state()["stalls"], 1)


class NeedsTests(AutorunCase):
    def text(self) -> str:
        data = self.data()
        return autorun.next_text(self.root, TASK, data, autorun.taskreview.summary(self.root, TASK, data))

    """`(needs: 3)`: a step done while a step it depends on was parked or not checked (AUTORUN-API section 1). Parsed like `(model: ...)`; the harness clears it."""

    def steps(self) -> list:
        return autorun.steps_of(self.root, TASK)

    def todo_text(self) -> str:
        return (self.task / "TODO.md").read_text(encoding="utf-8")

    def test_the_note_is_cut_from_the_step_and_parsed_with_the_other_notes_in_any_order(self) -> None:
        self.prepare(todo=(
            "# TODO\n\n- [x] one [check]\n- [?] two\n- [x] three (needs: 2)\n- [x] four (needs: 2, 3) [check]\n- [x] five (files: a.sql) (needs: 4) (model: m-a)\n"
            "- [x] six (needs: 3) (model: m-b) (files: b.sql, c.sql)\n- [ ] seven (needs: x)\n- [ ] eight (needs: 1,2 , 5)\n"
        ))
        steps = self.steps()
        self.assertEqual([(step["n"], step["text"], step["needs"]) for step in steps], [
            (1, "one", []), (2, "two", []), (3, "three", [2]), (4, "four", [2, 3]), (5, "five", [4]), (6, "six", [3]), (7, "seven (needs: x)", []), (8, "eight", [1, 2, 5]),
        ])
        self.assertEqual((steps[4]["files"], steps[4]["model"], steps[5]["files"], steps[5]["model"]), (["a.sql"], "m-a", ["b.sql", "c.sql"], "m-b"))
        self.assertTrue(steps[3]["check"])

    def test_the_state_of_a_step_is_one_rule(self) -> None:
        from core.autorunfiles import step_row, step_state

        self.prepare(todo="# TODO\n\n- [x] one\n- [?] two\n- [x] three (needs: 2)\n- [ ] four\n- [ ] five (needs: 2)\n")
        steps = self.steps()
        self.assertEqual([step_state(step) for step in steps], ["done", "parked", "not_verified", "todo", "todo"])
        self.assertEqual(step_state(steps[3], True), "running")
        self.assertEqual(step_state(steps[2], True), "not_verified", "done with needs wins over a call that is still listed")
        self.assertEqual(step_state(steps[0], True), "done")
        row = step_row(steps[2], None)
        self.assertEqual({key: row[key] for key in ("n", "text", "files", "state", "needs", "check", "running_call")}, {"n": 3, "text": "three", "files": [], "state": "not_verified", "needs": [2], "check": False, "running_call": None})
        self.assertEqual((row["done"], row["parked"]), (True, False), "the old booleans stay one more draft")
        self.assertEqual(step_row(steps[3], 7)["state"], "running")
        self.assertEqual(step_row(steps[3], 7)["running_call"], 7)

    def test_a_dropped_step_is_neither_open_nor_done_nor_parked(self) -> None:
        from core.autorunfiles import open_steps_of, step_row, step_state
        from modules.task import autorun_board, task as task_module

        self.prepare(todo="# TODO\n\n- [x] one\n- [-] two (dropped: the person said the backfill is not needed)\n- [ ] three\n- [-] four (files: a.sql) (dropped: not needed)\n")
        steps = self.steps()
        self.assertEqual([(step["n"], step["done"], step["parked"], step["dropped"]) for step in steps], [(1, True, False, False), (2, False, False, True), (3, False, False, False), (4, False, False, True)])
        self.assertEqual([step_state(step) for step in steps], ["done", "dropped", "todo", "dropped"])
        self.assertEqual(step_state(steps[1], True), "dropped", "a call that is still listed does not undo it")
        self.assertEqual([step["n"] for step in open_steps_of(steps)], [3])
        self.assertEqual(step_row(steps[1])["reason"], "the person said the backfill is not needed")
        self.assertEqual(step_row(steps[0])["reason"], "")
        self.assertEqual(task_module.todo_left(self.root, TASK), ["three"])
        card = autorun_board.card(self.root, TASK)
        self.assertEqual((card["left"], card["dropped"], card["done"], card["total"]), (1, 2, 1, 4))
        self.assertEqual([item["state"] for item in card["steps"]], ["done", "dropped", "todo", "dropped"])

    def test_the_harness_never_removes_a_note_and_the_push_tells_the_agent_to_when_the_needed_step_has_a_result(self) -> None:
        self.prepare(todo="# TODO\n\n- [ ] load [check]\n- [ ] clean\n- [ ] write [check]\n")
        self.dev("notes.md", "v1\n")
        self.on()
        parked = "# TODO\n\n- [x] load [check]\n- [?] clean\n- [x] write (needs: 2) [check]\n"
        (self.task / "TODO.md").write_text(parked, encoding="utf-8")
        self.pass_review()  # checkpoint 1
        autorun.on_stop(self.root, TASK)
        self.assertEqual(self.steps()[2]["needs"], [2], "a needed step that is not done keeps the note")
        self.assertEqual(autorun.needs_ready(self.steps()), [])
        done = "# TODO\n\n- [x] load [check]\n- [x] clean\n- [x] write (needs: 2) [check]\n"
        (self.task / "TODO.md").write_text(done, encoding="utf-8")
        autorun.on_stop(self.root, TASK)
        self.assertEqual(self.steps()[2]["needs"], [2], "the harness does not remove the note, whatever has passed")
        self.assertEqual(self.todo_text(), done)
        self.assertEqual(self.text(), autorun.say("autorun.next.needs", step=3, needs="2", task=TASK))
        self.assertTrue(autorun.can_move(self.root, TASK, self.data(), autorun.taskreview.summary(self.root, TASK, self.data())), "a note to settle is something to do")
        (self.task / "TODO.md").write_text("# TODO\n\n- [x] load [check]\n- [x] clean\n- [x] write [check]\n", encoding="utf-8")  # the agent checked the step and removed the note
        self.assertTrue(self.text().startswith(autorun.say("autorun.next.review", next="", after=3)[:8]), "no note left: the whole check is due")

    def test_a_dropped_step_counts_as_a_result_for_a_note_and_a_missing_step_too(self) -> None:
        self.prepare(todo="# TODO\n\n- [ ] a [check]\n- [ ] b\n- [ ] c [check]\n")
        self.dev("notes.md", "v1\n")
        self.on()
        (self.task / "TODO.md").write_text("# TODO\n\n- [x] a [check]\n- [x] b (needs: 1)\n- [x] c (needs: 2, 9) [check]\n", encoding="utf-8")
        self.assertEqual([step["n"] for step in autorun.needs_ready(self.steps())], [2, 3], "step 9 is not in the plan: nothing to wait for")
        (self.task / "TODO.md").write_text("# TODO\n\n- [x] a [check]\n- [-] b (dropped: the person said so)\n- [x] c (needs: 2) [check]\n", encoding="utf-8")
        self.assertEqual([step["n"] for step in autorun.needs_ready(self.steps())], [3], "a dropped step is a result")
        (self.task / "TODO.md").write_text("# TODO\n\n- [x] a [check]\n- [ ] b\n- [x] c (needs: 2) [check]\n", encoding="utf-8")
        self.assertEqual(autorun.needs_ready(self.steps()), [], "an open step is no result yet")

    def test_park_and_reopen_keep_the_needs_note_and_the_rest_of_the_line(self) -> None:
        from core.autorunfiles import reopen_step

        self.prepare(todo="# TODO\n\n- [ ] a (files: x.sql) (needs: 1) [check]\n- [ ] b\n")
        (self.task / "TODO.md").write_bytes(b"# TODO\n\n- [ ] a (files: x.sql) (needs: 1) [check]\r\n- [ ] b\n")
        self.assertTrue(autorun.park_step(self.root, TASK, 1))
        self.assertEqual((self.task / "TODO.md").read_bytes().decode("utf-8"), "# TODO\n\n- [?] a (files: x.sql) (needs: 1) [check]\r\n- [ ] b\n")
        self.assertFalse(autorun.park_step(self.root, TASK, 1), "it is parked already")
        self.assertTrue(reopen_step(self.root, TASK, 1))
        self.assertEqual((self.task / "TODO.md").read_bytes().decode("utf-8"), "# TODO\n\n- [ ] a (files: x.sql) (needs: 1) [check]\r\n- [ ] b\n")
        self.assertFalse(reopen_step(self.root, TASK, 1))
        self.assertFalse(reopen_step(self.root, TASK, 7))


class QuestionLineTests(AutorunCase):
    """QUESTIONS.md (AUTORUN-API section 5): `options` and `why` are new, the old lines parse as before."""

    def write(self, text: str) -> None:
        (self.task / "QUESTIONS.md").write_text("# Open questions\n\n" + text, encoding="utf-8")

    def test_a_new_line_with_options_and_why_in_either_order(self) -> None:
        self.prepare(todo="# TODO\n\n- [x] a\n- [?] b\n- [x] c (needs: 2)\n- [x] d (needs: 2, 1)\n- [ ] e\n")
        self.write(
            "- [ ] Q3 (step 2) Which calendar marks a late order? | options: Business days / All days | why: the cut-off date of step 2 depends on it | took: none\n"
            "- [ ] Q4 (step 2) Which file? | why: two files exist | options: 2025 file / 2026 file / the newest | took: used the 2026 file\n"
            "- [x] Q5 (check 1) The checks ran out | took: none | answer: go on, I read it | really\n"
            "- [ ] Q6 (step 5) Only text\n"
        )
        found = autorun.questions_of(self.root, TASK)
        self.assertEqual([item["id"] for item in found], ["Q3", "Q4", "Q5", "Q6"])
        first = found[0]
        self.assertEqual((first["step"], first["checkpoint"], first["text"], first["why"], first["took"], first["open"], first["answered"], first["answer"]),
                         (2, None, "Which calendar marks a late order?", "the cut-off date of step 2 depends on it", "none", True, False, ""))
        self.assertEqual(first["options"], [{"label": "Business days"}, {"label": "All days"}])
        self.assertEqual(first["leaning"], [3, 4], "the steps whose `needs` hold this step")
        second = found[1]
        self.assertEqual((second["text"], second["why"], second["took"], [item["label"] for item in second["options"]]), ("Which file?", "two files exist", "used the 2026 file", ["2025 file", "2026 file", "the newest"]))
        third = found[2]
        self.assertEqual((third["step"], third["checkpoint"], third["answered"], third["answer"], third["open"], third["leaning"]), (1, 1, True, "go on, I read it | really", False, [4]), "a checkpoint question: step is N for both")
        self.assertEqual((found[3]["options"], found[3]["why"], found[3]["took"], found[3]["leaning"]), ([], "", "", []), "a line with no `took` is read as before")

    def test_an_old_line_parses_as_it_did(self) -> None:
        self.prepare()
        self.write(
            "- [ ] Q1 (step 4) 来源表是 orders 还是 orders_v2？ | took: none\n- [ ] Q2 (step 7) keep it? | took: kept it\n"
            "- [ ] Q3 (step 5) [held: bash] az devops work-item update --id 123 | took: held\n- [x] Q4 (step 2) 时区？ | took: UTC | answer: UTC，对 | really\n"
        )
        found = autorun.questions_of(self.root, TASK)
        self.assertEqual([(item["id"], item["step"], item["checkpoint"], item["text"], item["took"], item["open"], item["held"]) for item in found], [
            ("Q1", 4, None, "来源表是 orders 还是 orders_v2？", "none", True, False), ("Q2", 7, None, "keep it?", "kept it", True, False),
            ("Q3", 5, None, "[held: bash] az devops work-item update --id 123", "held", True, True), ("Q4", 2, None, "时区？", "UTC", False, False),
        ])
        self.assertEqual((found[3]["answer"], found[0]["options"], found[0]["why"], found[0]["leaning"]), ("UTC，对 | really", [], "", []))

    def test_the_page_reads_the_fields_of_section_5_and_a_question_that_is_open_has_no_answer(self) -> None:
        from core.autorunfiles import question_row

        self.prepare()
        self.write("- [ ] Q1 (step 2) Which? | options: A / B | why: because | took: none\n- [x] Q2 (step 3) Done? | took: none | answer: yes\n")
        rows = [question_row(item) for item in autorun.questions_of(self.root, TASK)]
        self.assertEqual(rows[0], {"id": "Q1", "step": 2, "checkpoint": None, "text": "Which?", "options": [{"label": "A"}, {"label": "B"}], "why": "because", "leaning": [], "answered": False, "answer": None})
        self.assertEqual((rows[1]["answered"], rows[1]["answer"]), (True, "yes"))

    def test_what_the_harness_writes_is_what_it_reads(self) -> None:
        from core.autorunfiles import append_question

        self.prepare()
        self.assertEqual(append_question(self.root, TASK, 2, "Which calendar?", options=["Business days", "All | days"], why="the cut-off"), "Q1")
        self.assertEqual(append_question(self.root, TASK, 3, "Checks used up", checkpoint=True), "Q2")
        text = (self.task / "QUESTIONS.md").read_text(encoding="utf-8")
        self.assertIn("- [ ] Q1 (step 2) Which calendar? | options: Business days / All days | why: the cut-off | took: none\n", text.replace("All  days", "All days").replace("All / days", "All days"))
        found = autorun.questions_of(self.root, TASK)
        self.assertEqual([(item["id"], item["checkpoint"], item["why"]) for item in found], [("Q1", None, "the cut-off"), ("Q2", 3, "")])
        self.assertEqual(len(found[0]["options"]), 2, "a `|` or ` / ` inside a label cannot split a line or an option")


class QuestionsStateTests(AutorunCase):
    """The questions state (AUTORUN-API section 2 and 5): no step can move and questions are open. The agent may stop, the board does not wake it, nothing is asked in the chat."""

    TODO = "# TODO\n\n- [ ] load [check]\n- [ ] clean\n- [ ] write [check]\n"
    QUESTIONS = (
        "# Open questions\n\n- [ ] Q1 (step 2) Which calendar? | options: Business days / All days | why: the cut-off depends on it | took: none\n"
        "- [ ] Q2 (step 2) Which file? | took: none\n"
    )
    IDLE = {"turns": [{"id": "t1", "state": "complete", "message": {"text": "go"}, "responseParts": []}], "activeTurn": None}

    def wait(self) -> None:
        """The run is on; step 1 and 3 are done (3 `needs` 2), step 2 is parked with two questions, the first checkpoint passed and the whole check waits (a `[?]` step); then the Stop hook puts the run in the questions state."""
        self.prepare(todo=self.TODO)
        self.dev("notes.md", "v1\n")
        self.on(options={"manager_model": {"id": "m-big"}, "worker": {"default": "m-mid"}, "compact_percent": 60})
        (self.task / "TODO.md").write_text("# TODO\n\n- [x] load [check]\n- [?] clean\n- [x] write (needs: 2) [check]\n", encoding="utf-8")
        (self.task / "QUESTIONS.md").write_text(self.QUESTIONS, encoding="utf-8")
        self.pass_review()
        output = self.stop()
        self.assertNotEqual(output.get("decision"), "block", output)

    def steps_of_task(self) -> list:
        return autorun.steps_of(self.root, TASK)

    def test_the_stop_hook_lets_the_agent_stop_and_pushes_nothing(self) -> None:
        self.wait()
        run = self.run_state()
        self.assertEqual(run["state"], "questions")
        self.assertIsNone(run["stopped"])
        self.assertTrue(run["questions_at"])
        self.assertIn("autorun-questions", [event["what"] for event in self.data()["events"]])
        self.assertIsNone(autorun.on_stop(self.root, TASK), "nothing is pushed in that state")
        self.assertNotEqual(self.stop(stop_hook_active=True).get("decision"), "block")
        self.assertEqual(self.run_state()["state"], "questions", "a later Stop does not end it")
        self.assertEqual(self.steps_of_task()[2]["needs"], [2], "the note stays: step 2 is not done")

    def test_the_old_ask_in_the_chat_is_gone(self) -> None:
        from core import messages

        self.assertNotIn("autorun.next.questions", messages.table("en"))
        self.assertNotIn("autorun.next.questions", messages.table("zh"))
        self.wait()
        data = self.data()
        self.assertNotIn("Q1", autorun.next_text(self.root, TASK, data, autorun.taskreview.summary(self.root, TASK, data)))

    def test_the_board_relay_does_not_wake_it(self) -> None:
        from modules.task import autorun_relay

        self.wait()
        sent: list = []
        for after in (0, 600, 3600):
            moment = datetime.now(timezone.utc) + timedelta(seconds=after)
            self.assertEqual(autorun_relay.step(self.root, TASK, self.IDLE, "idle", {}, lambda text, model: sent.append(text), moment), "off")
        self.assertEqual(sent, [])
        self.assertFalse(autorun.is_on(self.data()))
        self.assertTrue(autorun.is_live(self.data()))

    def test_the_status_and_the_card_and_the_plan_say_questions(self) -> None:
        from modules.task import autorun_board

        self.wait()
        self.assertEqual(autorun.status(self.root, NAME)["autorun"], "questions")
        self.assertNotIn("cannot_turn_on", autorun.status(self.root, NAME))
        self.assertEqual(subagents.status(self.root, NAME)["subagents"]["autorun"], "questions")
        self.assertEqual(subagents.row_of(self.data(), self.root)["autorun"], "questions")
        card = autorun_board.card(self.root, TASK)
        self.assertEqual((card["autorun"], card["show"]), ("questions", True), "`questions` counts as on for the page")
        self.assertEqual([(step["n"], step["state"], step["needs"]) for step in card["steps"]], [(1, "done", []), (2, "parked", []), (3, "not_verified", [2])])
        self.assertEqual([(item["id"], item["step"], item["leaning"], item["answered"]) for item in card["questions"]], [("Q1", 2, [3], False), ("Q2", 2, [3], False)])
        self.assertEqual(card["questions"][0]["options"], [{"label": "Business days"}, {"label": "All days"}])
        view = subagents.view(self.root, TASK)
        self.assertEqual([(step["n"], step["state"], step["needs"], step["running_call"]) for step in view["steps"]], [(1, "done", [], None), (2, "parked", [], None), (3, "not_verified", [2], None)])
        self.assertEqual([item["id"] for item in view["questions"]], ["Q1", "Q2"])
        self.assertEqual(view["status"]["autorun"], "questions")

    def test_a_stopped_card_keeps_text_and_detail_beside_why(self) -> None:
        from modules.task import autorun_board

        self.wait()
        autorun.turn_off(self.root, NAME, interactive=True)
        stopped = autorun_board.card(self.root, TASK)["stopped"]
        self.assertEqual((stopped["why"], stopped["detail"], stopped["text"]), ("person", "", autorun.say("autorun.why.person")))
        with task_ops.locked(self.root, TASK) as data:
            data["autorun"]["stopped"] = {"why": "stalled", "at": stopped["at"]}  # an old record has no detail and a word that is gone
        old = autorun_board.card(self.root, TASK)["stopped"]
        self.assertEqual((old["why"], old["detail"], old["text"]), ("stalled", "", autorun.say("autorun.why.stalled")))

    def test_the_relay_decide_moves_an_on_run_to_questions_when_nothing_can_move(self) -> None:
        from modules.task import autorun_relay

        self.prepare(todo=self.TODO)
        self.dev("notes.md", "v1\n")
        self.on()
        (self.task / "TODO.md").write_text("# TODO\n\n- [x] load [check]\n- [?] clean\n- [x] write [check]\n", encoding="utf-8")
        (self.task / "QUESTIONS.md").write_text(self.QUESTIONS, encoding="utf-8")
        self.pass_review()  # checkpoint 1; the whole check waits for the parked step
        sent: list = []
        start = datetime.now(timezone.utc)
        results = [autorun_relay.step(self.root, TASK, self.IDLE, "idle", {}, lambda text, model: sent.append(text), start + timedelta(seconds=after)) for after in (0, 3600)]
        self.assertEqual(results, ["wait", "questions"])
        self.assertEqual((sent, self.run_state()["state"]), ([], "questions"))

    def test_a_stalled_run_with_nothing_to_park_waits_for_the_person(self) -> None:
        """The stall of a run whose steps are all done or parked and whose checkpoints have passed has no step to park: the question is for step 0 and the run waits in the questions state."""
        self.prepare(todo="# TODO\n\n- [x] only [check]\n")
        self.dev("notes.md", "v1\n")
        with task_ops.locked(self.root, TASK) as data:
            data["autorun"] = {"state": "on", "started_at": datetime.now(timezone.utc).isoformat(), "stalls": 0, "max_stalls": 3, "calls": {}, "claims": {}}
        self.pass_review()
        info = autorun.taskreview.summary(self.root, TASK, self.data())
        with task_ops.locked(self.root, TASK) as data:
            autorun.park_stalled(self.root, TASK, data, autorun.steps_of(self.root, TASK), info)
        self.assertEqual(self.run_state()["state"], "questions")
        self.assertEqual([(item["step"], item["open"]) for item in autorun.questions_of(self.root, TASK)], [(0, True)])


class AnswerTests(QuestionsStateTests):
    """`autorun.answer`: the person's answers are written under the task lock; the last one opens the parked steps and puts the run back to `on` (AUTORUN-API section 6)."""

    def lines(self) -> str:
        return (self.task / "QUESTIONS.md").read_text(encoding="utf-8")

    def answer(self, answers: Any, interactive: Optional[bool] = True) -> Dict[str, Any]:
        return autorun.answer(self.root, NAME, answers, interactive=interactive)

    def test_a_part_of_the_answers_is_written_and_the_run_keeps_waiting(self) -> None:
        self.wait()
        found = self.answer([{"id": "Q1", "option": 1}])
        self.assertEqual((found["autorun"], found["answered"], found["open"], found["reopened"]), ("questions", ["Q1"], ["Q2"], []))
        self.assertIn("- [x] Q1 (step 2) Which calendar? | options: Business days / All days | why: the cut-off depends on it | took: none | answer: All days\n", self.lines())
        self.assertIn("- [ ] Q2 (step 2) Which file? | took: none\n", self.lines())
        run = self.run_state()
        self.assertEqual(run["state"], "questions")
        self.assertFalse(run["relay_wanted"], "the agent is not woken: a question is still open")
        self.assertIn("- [?] clean", (self.task / "TODO.md").read_text(encoding="utf-8"), "the parked step stays parked")
        self.assertEqual([(item["id"], item["answered"], item["answer"]) for item in autorun.questions_of(self.root, TASK)], [("Q1", True, "All days"), ("Q2", False, "")])

    def test_the_last_answer_opens_the_parked_steps_and_puts_the_run_back_to_on_with_the_same_picks(self) -> None:
        self.wait()
        picks = dict(self.run_state()["picks"])
        self.assertEqual(picks["main_model"], "m-big")
        self.answer([{"id": "Q1", "text": "Business days"}])
        found = self.answer([{"id": "Q2", "text": "  the 2025   file \n"}])
        self.assertEqual((found["autorun"], found["open"], found["reopened"]), ("on", [], [2]))
        self.assertIn("- [x] Q2 (step 2) Which file? | took: none | answer: the 2025 file\n", self.lines(), "the answer is one line")
        self.assertEqual((self.task / "TODO.md").read_text(encoding="utf-8"), "# TODO\n\n- [x] load [check]\n- [ ] clean\n- [x] write (needs: 2) [check]\n")
        run = self.run_state()
        self.assertEqual((run["state"], run["picks"], run["stopped"]), ("on", picks, None), "same picks, nothing stopped")
        self.assertTrue(run["relay_wanted"], "the board wakes the agent")
        self.assertEqual((run["stalls"], run["in_row"], run["relay"]["next_at"]), (0, 0, ""))
        self.assertEqual(autorun.status(self.root, NAME)["autorun"], "on")
        self.assertIn("autorun-answers", [event["what"] for event in self.data()["events"]])
        self.assertTrue(found["next"])

    def test_both_answers_in_one_request_work_and_the_relay_wakes_the_agent_when_the_chat_is_idle(self) -> None:
        from modules.task import autorun_relay

        self.wait()
        self.assertEqual(self.answer([{"id": "Q1", "option": 0}, {"id": "Q2", "text": "x"}])["autorun"], "on")
        sent: list = []
        start = datetime.now(timezone.utc)
        for after in (0, 3600):
            autorun_relay.step(self.root, TASK, self.IDLE, "idle", {}, lambda text, model: sent.append(text), start + timedelta(seconds=after))
        self.assertEqual(sent, [autorun.relay_text(self.root, TASK)])

    def test_the_reopened_step_is_done_the_agent_removes_the_note_and_the_run_ends_done(self) -> None:
        self.wait()
        self.answer([{"id": "Q1", "option": 0}, {"id": "Q2", "text": "x"}])
        (self.task / "TODO.md").write_text("# TODO\n\n- [x] load [check]\n- [x] clean\n- [x] write (needs: 2) [check]\n", encoding="utf-8")
        output = self.stop()
        self.assertEqual(output.get("decision"), "block", output)
        self.assertIn(autorun.say("autorun.next.needs", step=3, needs="2", task=TASK), output["reason"])
        self.assertEqual(autorun.steps_of(self.root, TASK)[2]["needs"], [2], "the harness does not remove the note")
        (self.task / "TODO.md").write_text("# TODO\n\n- [x] load [check]\n- [x] clean\n- [x] write [check]\n", encoding="utf-8")  # the agent checked step 3 and removed the note
        self.pass_review()  # the whole check, now due
        self.assertNotEqual(self.stop().get("decision"), "block")
        run = self.run_state()
        self.assertEqual((run["state"], run["stopped"]["why"]), ("off", "done"))

    def test_a_question_of_a_checkpoint_reopens_no_step_and_the_run_goes_on_to_done(self) -> None:
        self.prepare(todo="# TODO\n\n- [ ] only step [check]\n")
        self.dev("notes.md", "v1\n")
        self.on()
        (self.task / "TODO.md").write_text("# TODO\n\n- [x] only step [check]\n", encoding="utf-8")
        (self.task / "QUESTIONS.md").write_text("# Open questions\n\n- [ ] Q1 (check 1) The checks ran out | took: none\n", encoding="utf-8")
        self.pass_review()
        self.stop()
        self.assertEqual(self.run_state()["state"], "questions")
        found = self.answer([{"id": "Q1", "text": "go on"}])
        self.assertEqual((found["autorun"], found["reopened"]), ("on", []))
        self.assertNotEqual(self.stop().get("decision"), "block")
        self.assertEqual(self.run_state()["stopped"]["why"], "done")

    def test_a_run_that_is_on_takes_answers_too(self) -> None:
        self.prepare(todo=self.TODO)
        self.on()
        (self.task / "TODO.md").write_text("# TODO\n\n- [ ] load [check]\n- [?] clean\n- [ ] write [check]\n", encoding="utf-8")
        (self.task / "QUESTIONS.md").write_text("# Open questions\n\n- [ ] Q1 (step 2) Which? | took: none\n- [ ] Q2 (step 7) Other? | took: none\n", encoding="utf-8")
        self.assertEqual(self.answer([{"id": "Q1", "text": "this one"}])["autorun"], "on")
        self.assertIn("- [?] clean", (self.task / "TODO.md").read_text(encoding="utf-8"), "a question is still open")
        found = self.answer([{"id": "Q2", "text": "that"}])
        self.assertEqual((found["autorun"], found["reopened"]), ("on", [2]))
        self.assertIn("- [ ] clean", (self.task / "TODO.md").read_text(encoding="utf-8"))
        self.assertTrue(self.run_state()["relay_wanted"])

    def test_a_parked_step_with_one_question_of_its_own_open_stays_parked(self) -> None:
        self.wait()
        (self.task / "QUESTIONS.md").write_text(self.QUESTIONS + "- [ ] Q3 (step 2) Another thing? | took: none\n- [ ] Q4 (step 3) A held call | took: held\n", encoding="utf-8")
        found = self.answer([{"id": "Q1", "option": 0}, {"id": "Q2", "text": "x"}])
        self.assertEqual((found["autorun"], found["open"], found["reopened"]), ("questions", ["Q3", "Q4"], []))
        found = self.answer([{"id": "Q3", "text": "no"}, {"id": "Q4", "text": "no"}])
        self.assertEqual((found["autorun"], found["reopened"]), ("on", [2]))

    def test_refused_answers_write_nothing(self) -> None:
        self.wait()
        before = self.lines()
        for answers, needle in (
            ([{"id": "Q1", "option": 0}, {"id": "Q9", "text": "x"}], "Q9"), ([{"id": "Q1", "option": 5}], "Q1"), ([{"id": "Q1", "option": -1}], "Q1"), ([{"id": "Q2", "option": 0}], "Q2"),
            ([{"id": "Q1"}], ""), ([{"text": "x"}], ""), ([{"id": "Q1", "text": "  "}], ""), ([{"id": "Q1", "option": True}], ""), ([{"id": "Q1", "text": "a"}, {"id": "Q1", "text": "b"}], "Q1"),
            ([], ""), (None, ""), ("Q1", ""), ([["Q1", "x"]], ""),
        ):
            with self.assertRaises(CommandError, msg=answers) as caught:
                self.answer(answers)
            self.assertIn(needle, str(caught.exception))
            self.assertEqual(self.lines(), before, answers)
        self.answer([{"id": "Q1", "option": 0}])
        taken = self.lines()
        with self.assertRaises(StateRefused) as caught:
            self.answer([{"id": "Q2", "text": "fresh"}, {"id": "Q1", "text": "again"}])
        self.assertIn("Q1", str(caught.exception))
        self.assertEqual(self.lines(), taken, "the answer to Q2 was not written either: all or none")
        self.assertEqual(self.run_state()["state"], "questions")

    def test_an_answer_with_an_option_and_a_text_keeps_both(self) -> None:
        self.wait()
        self.answer([{"id": "Q1", "option": 1, "text": "but not on bank holidays"}, {"id": "Q2", "option": None, "text": "x"}])
        self.assertIn("| answer: All days: but not on bank holidays", self.lines())
        self.assertIn("| answer: x", self.lines())

    def test_an_answer_of_several_lines_keeps_its_line_breaks_and_reads_back_the_same(self) -> None:
        self.wait()
        self.answer([{"id": "Q1", "text": "first line\r\n\n  - indented   point\n- [ ] Q9 (step 1) not a question\n"}])
        text = self.lines()
        self.assertIn("| answer: first line\n  > \n  >   - indented point\n  > - [ ] Q9 (step 1) not a question\n", text, "the next lines follow the question's line, marked")
        found = autorun.questions_of(self.root, TASK)
        self.assertEqual([(item["id"], item["answered"]) for item in found], [("Q1", True), ("Q2", False)], "an indented question of the person's words is no question")
        self.assertEqual(found[0]["answer"], "first line\n\n  - indented point\n- [ ] Q9 (step 1) not a question")
        self.answer([{"id": "Q2", "text": "one"}])
        self.assertEqual(autorun.questions_of(self.root, TASK)[1]["answer"], "one")

    def test_an_answer_keeps_the_size_cap_with_its_line_breaks(self) -> None:
        self.wait()
        self.answer([{"id": "Q1", "text": "\n".join(["x" * 99] * 30)}])
        found = autorun.questions_of(self.root, TASK)[0]["answer"]
        self.assertLessEqual(len(found), autorun.ANSWER_MAX if hasattr(autorun, "ANSWER_MAX") else 1000)
        self.assertGreater(found.count("\n"), 5)

    def test_a_task_that_is_not_in_a_run_or_a_caller_that_is_not_a_person_is_refused(self) -> None:
        self.wait()
        before = self.lines()
        self.prompt(autorun.say("autorun.relay.text", task=TASK))  # 1.9.13: the turn the board's relay started: the agent may not answer for the person
        with self.assertRaises(CommandError) as caught:
            self.answer([{"id": "Q1", "option": 0}], interactive=False)
        self.assertEqual(str(caught.exception), autorun.say("autorun.answer.not_person", name=NAME))
        self.assertEqual(self.lines(), before)
        with task_ops.locked(self.root, TASK) as data:
            data.pop("autorun", None)  # 1.9.7 (C9): only a task that never ran is refused; a run that is off takes the answers (test_the_answers_of_a_run_that_is_off_are_kept)
        with self.assertRaises(CommandError) as caught:
            self.answer([{"id": "Q1", "option": 0}])
        self.assertEqual(str(caught.exception), autorun.say("autorun.answer.not_run", name=NAME))
        self.assertEqual(self.lines(), before)

    def test_the_answers_of_a_run_that_is_off_are_kept_and_the_run_stays_off(self) -> None:
        self.wait()
        autorun.turn_off(self.root, NAME, interactive=True)
        result = self.answer([{"id": "Q1", "option": 0}])
        self.assertEqual((result["autorun"], result["answered"], result["open"]), ("off", ["Q1"], ["Q2"]))
        self.assertEqual(self.run_state()["state"], "off")
        self.assertTrue(autorun.questions_of(self.root, TASK)[0]["answered"])
        self.assertEqual(result["next"], autorun.say("autorun.answer.next.off", count=1, steps=""))

    def test_the_person_can_turn_a_run_that_waits_off(self) -> None:
        self.wait()
        result = autorun.turn_off(self.root, NAME, interactive=True)
        self.assertEqual(result["autorun"], "off")
        run = self.run_state()
        self.assertEqual((run["state"], run["stopped"]["why"]), ("off", "person"))

    def test_the_agent_writes_the_answers_the_person_gave_in_this_turn(self) -> None:
        """1.9.13: the person answers in the chat ("Q1: Business days"); the agent writes it with the command. The record says the answer, as the board's Answers window would."""
        self.wait()
        self.prompt("Q1: Business days. Q2 later.")
        found = self.answer([{"id": "Q1", "text": "Business days"}], interactive=False)
        self.assertEqual((found["answered"], found["open"]), (["Q1"], ["Q2"]))
        self.assertTrue(autorun.questions_of(self.root, TASK)[0]["answered"])

    def test_the_terminal_command_writes_the_same_and_the_agent_only_with_the_persons_words(self) -> None:
        from modules.task import commands

        self.wait()
        self.prompt(autorun.say("autorun.relay.text", task=TASK))
        self.assertIn(autorun.say("autorun.answer.not_person", name=NAME).split("。")[0][:20], self.refused("task", "autorun", "answer", "Q1", "x"))
        self.assertEqual(self.lines(), self.QUESTIONS)
        parser = argparse.ArgumentParser()
        commands.register_task(parser.add_subparsers(dest="top"))
        args = parser.parse_args(["task", "autorun", "answer", "Q1", "Business days", "--task", NAME])
        self.assertFalse(getattr(args, "person_only", False))  # the agent reads the answer as JSON
        with mock.patch.object(commands, "repo_root", return_value=self.root), mock.patch("core.approval.terminal_person", return_value=True):
            found = args.handler(args)
            self.assertEqual((found["autorun"], found["answered"], found["open"]), ("questions", ["Q1"], ["Q2"]))
            second = parser.parse_args(["task", "autorun", "answer", "Q2", "the 2026 file", "--task", NAME])
            found = second.handler(second)
        self.assertEqual((found["autorun"], found["reopened"]), ("on", [2]))
        self.assertIn("| answer: Business days\n", self.lines())
        self.assertIn("| answer: the 2026 file\n", self.lines())


class HandTickTests(AutorunCase):
    """1.9.15 (work PC, 2026-12-07): the person said "update the questions with my answers"; the agent edited QUESTIONS.md by hand, 56 edits, and the page went on asking all 55, since only the record
    of task.json counts (`AnsweredRecordTests`). In a turn the person started, the ticks of that turn count. A tick of any other turn stays open until the person says so (`answer --ticked`)."""

    TODO = QuestionsStateTests.TODO
    QUESTIONS = QuestionsStateTests.QUESTIONS
    wait = QuestionsStateTests.wait

    def lines(self) -> str:
        return (self.task / "QUESTIONS.md").read_text(encoding="utf-8")

    def tick(self, *names: str, answer: str = "as the person said", hook: bool = True) -> None:
        """The agent's edit of the file: the lines of `names` get `[x]` and an answer; then the PostToolUse of that edit (left out: a shell command wrote it)."""
        text = self.lines()
        for name in names:
            line = next(item for item in text.splitlines() if item.startswith(f"- [ ] {name} "))
            text = text.replace(line, line.replace("- [ ]", "- [x]", 1) + (f" | answer: {answer}" if answer else ""))
        (self.task / "QUESTIONS.md").write_text(text, encoding="utf-8")
        if hook:
            data = post_tool(SESSION, "Write", {"path": f"{TASK}/QUESTIONS.md", "file_text": "x"})
            data["cwd"] = str(self.root)
            self.hook(data)

    def card(self) -> Dict[str, Any]:
        from modules.task import autorun_board

        return autorun_board.card(self.root, NAME)

    def open_ids(self) -> list:
        return [item["id"] for item in autorun.questions_of(self.root, TASK) if item["open"]]

    def test_a_tick_in_the_persons_turn_counts_and_the_card_follows_the_file(self) -> None:
        self.wait()
        self.prompt("Q1 is business days. Update the questions with what I said.")
        self.tick("Q1")
        self.assertEqual(self.data()["answered_questions"], ["Q1"])
        card = self.card()
        self.assertEqual((card["questions_open"], [(item["id"], item["answered"]) for item in card["questions"]]), (1, [("Q1", True), ("Q2", False)]))
        self.assertEqual(card["questions"][0]["answer"], "as the person said")
        self.assertEqual(self.run_state()["state"], "questions", "one is still open: the run waits")
        self.tick("Q2")
        self.assertEqual((self.open_ids(), self.run_state()["state"]), ([], "on"), "the last one: as `answer`, the run goes on")
        self.assertIn("- [ ] clean", (self.task / "TODO.md").read_text(encoding="utf-8"), "and the parked step is open again")

    def test_a_tick_written_by_a_shell_command_is_seen_when_the_turn_ends(self) -> None:
        self.wait()
        self.prompt("both are answered as I said before")
        self.tick("Q1", "Q2", hook=False)
        self.assertEqual(self.open_ids(), ["Q1", "Q2"])
        output = self.stop()
        self.assertEqual(self.open_ids(), [])
        self.assertEqual((self.run_state()["state"], output.get("decision")), ("on", "block"), "the run is on again and the agent is pushed on in the same turn")

    def test_after_the_run_pushed_the_agent_on_the_turn_is_no_longer_the_persons(self) -> None:
        self.wait()
        self.prompt("Q1: business days")
        self.tick("Q1")
        self.tick("Q2", hook=False)  # written while the person's turn was still theirs: taken at the Stop below, and the run goes on
        self.assertEqual(self.stop().get("decision"), "block")
        with open(self.task / "QUESTIONS.md", "a", encoding="utf-8") as handle:
            handle.write("- [ ] Q3 (step 2) Which region? | took: none\n")
        self.tick("Q3", answer="the agent's own guess")
        self.stop()
        self.assertEqual((self.open_ids(), self.data()["answered_questions"]), (["Q3"], ["Q1", "Q2"]))
        with self.assertRaises(CommandError):
            autorun.answer(self.root, NAME, [{"id": "Q3", "text": "the agent's own guess"}], interactive=False)

    def test_a_run_the_person_stopped_keeps_the_answers_and_stays_off(self) -> None:
        """The case of the photo: Autorun stopped (a person switched it off), 55 questions, the agent ticks them in the person's turn."""
        self.wait()
        autorun.turn_off(self.root, NAME, interactive=True)
        self.prompt("我之前已经回答了很多了，按我的回答更新 QUESTIONS.md")
        self.tick("Q1", "Q2")
        card = self.card()
        self.assertEqual((card["questions_open"], [item["answered"] for item in card["questions"]], card["autorun"]), (0, [True, True], "off"))

    def test_a_tick_in_a_turn_the_board_started_answers_nothing(self) -> None:
        self.wait()
        self.prompt(autorun.say("autorun.relay.text", task=TASK))
        self.tick("Q1", "Q2")
        self.stop()
        self.assertEqual((self.open_ids(), self.data()["answered_questions"], self.run_state()["state"]), (["Q1", "Q2"], [], "questions"))

    def test_a_tick_of_an_earlier_turn_stays_open_in_the_persons_turn_and_the_agent_is_told_the_way(self) -> None:
        self.wait()
        self.prompt(autorun.say("autorun.relay.text", task=TASK))
        self.tick("Q1")  # the agent, on its own, while the run pushed it
        self.stop()
        told = self.context(self.prompt("how is it going?"))
        self.assertIn("task autorun answer --ticked", told)
        self.assertIn("Q1", told)
        self.tick("Q2")  # in the person's turn: this one counts, the old one does not
        self.stop()
        self.assertEqual((self.open_ids(), self.data()["answered_questions"]), (["Q1"], ["Q2"]))
        self.assertNotIn("--ticked", self.context(self.prompt(autorun.say("autorun.relay.text", task=TASK))), "a turn of the board is not told: the command is refused there")

    def test_while_the_run_is_on_no_tick_counts_even_in_the_persons_turn(self) -> None:
        self.wait()
        self.answer([{"id": "Q1", "text": "Business days"}, {"id": "Q2", "text": "the 2026 file"}])
        self.assertEqual(self.run_state()["state"], "on")
        self.prompt("go on, and keep the notes short")
        with open(self.task / "QUESTIONS.md", "a", encoding="utf-8") as handle:
            handle.write("- [ ] Q3 (step 2) Which region? | took: none\n")
        self.tick("Q3", answer="the agent's own guess")
        self.assertEqual((self.open_ids(), self.data()["answered_questions"]), (["Q3"], ["Q1", "Q2"]))

    def test_answer_ticked_takes_every_hand_ticked_line_on_the_persons_word_only(self) -> None:
        self.wait()
        self.prompt(autorun.say("autorun.relay.text", task=TASK))
        self.tick("Q1", "Q2")
        self.stop()
        with self.assertRaises(CommandError):
            autorun.answer_ticked(self.root, NAME, interactive=False)  # the board's turn: not the person's word
        self.assertEqual(self.open_ids(), ["Q1", "Q2"])
        self.prompt("the ticked ones are answered, count them")
        found = autorun.answer_ticked(self.root, NAME, interactive=False)
        self.assertEqual((found["answered"], found["open"], found["reopened"], found["autorun"]), (["Q1", "Q2"], [], [2], "on"))
        with self.assertRaises(CommandError):
            autorun.answer_ticked(self.root, NAME, interactive=True)  # nothing is ticked and open now

    def test_the_command_line_takes_ticked_alone_or_a_question_with_its_answer(self) -> None:
        from modules.task import commands

        self.wait()
        self.tick("Q1", hook=False)
        parser = argparse.ArgumentParser()
        commands.register_task(parser.add_subparsers(dest="top"))
        with mock.patch.object(commands, "repo_root", return_value=self.root), mock.patch("core.approval.terminal_person", return_value=True):
            for bad in (["Q1"], ["--ticked", "Q2", "x"], []):
                with self.assertRaises(CommandError):
                    args = parser.parse_args(["task", "autorun", "answer", *bad, "--task", NAME])
                    args.handler(args)
            args = parser.parse_args(["task", "autorun", "answer", "--ticked", "--task", NAME])
            self.assertEqual(args.handler(args)["answered"], ["Q1"])
            args = parser.parse_args(["task", "autorun", "answer", "Q2", "the 2026 file", "--task", NAME])
            self.assertEqual(args.handler(args)["answered"], ["Q2"])

    def test_the_turn_that_picks_the_task_up_takes_its_own_ticks_only(self) -> None:
        """A new chat: the first prompt comes before `task open`, so the list of the earlier ticks is made when the session takes the task."""
        self.wait()
        self.prompt(autorun.say("autorun.relay.text", task=TASK))
        self.tick("Q1")
        self.stop()
        other = "sess-new-chat"
        self.prompt("Go on with the task job1. Q2 is the 2026 file, write that down.", session=other)
        self.open(session=other)
        text = self.lines()
        line = next(item for item in text.splitlines() if item.startswith("- [ ] Q2 "))
        (self.task / "QUESTIONS.md").write_text(text.replace(line, line.replace("- [ ]", "- [x]", 1) + " | answer: the 2026 file"), encoding="utf-8")
        data = post_tool(other, "Write", {"path": f"{TASK}/QUESTIONS.md", "file_text": "x"})
        data["cwd"] = str(self.root)
        self.hook(data)
        self.assertEqual((self.open_ids(), self.data()["answered_questions"]), (["Q1"], ["Q2"]))

    def test_an_old_task_keeps_the_answers_it_had_when_the_record_is_first_written(self) -> None:
        self.wait()
        self.answer([{"id": "Q1", "text": "Business days"}])
        autorun.turn_off(self.root, NAME, interactive=True)
        path = self.task / ".task" / "task.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data.pop("answered_questions")  # a task from before the record
        path.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(self.open_ids(), ["Q2"], "no record and no live run: a ticked line with an answer counts (the old rule)")
        self.prompt("Q2 is settled, tick it")
        self.tick("Q2", answer="")  # no `| answer:`: open by the old rule, so the tick of this turn is what counts
        self.assertEqual((self.open_ids(), self.data()["answered_questions"]), ([], ["Q1", "Q2"]), "the record is written with what counted before it")

    def answer(self, answers: Any, interactive: Optional[bool] = True) -> Dict[str, Any]:
        return autorun.answer(self.root, NAME, answers, interactive=interactive)


class LedgerTests(AutorunCase):
    def test_append_and_read_skip_a_bad_line_and_never_raise(self) -> None:
        self.prepare()
        self.assertEqual(autorun.ledger_read(self.root, TASK), [])
        autorun.ledger_append(self.root, TASK, {"event": "start", "call": 1})
        with (self.task / ".task" / "autorun-run.jsonl").open("a", encoding="utf-8") as handle:
            handle.write("{half a line\n[1]\n")
        autorun.ledger_append(self.root, TASK, {"event": "end", "call": 1, "result": "done"})
        self.assertEqual([row["event"] for row in autorun.ledger_read(self.root, TASK)], ["start", "end"])
        autorun.ledger_append(self.root, "no/such/task", {"x": object()})  # does not raise

    def test_the_relay_text_is_fixed_words_with_the_task(self) -> None:
        self.prepare()
        self.assertIn(TASK, autorun.relay_text(self.root, TASK))


if __name__ == "__main__":
    import unittest

    unittest.main()


class BadSettingTests(AutorunCase):
    """A setting that is not a whole number falls back to its default instead of stopping a command or a hook."""

    def test_words_where_numbers_belong(self) -> None:
        from modules.task import boardserve

        override = self.root / ".harness" / "policies" / "task.override.json"
        override.write_text(json.dumps({"autorun": {key: "abc" for key in autorun.DEFAULTS}, "board": {"port": "abc"}}), encoding="utf-8")
        self.assertEqual(autorun.settings(self.root), autorun.DEFAULTS)
        self.assertEqual(boardserve.settings(self.root)["port"], 8765)


class WaitingCheckpointTests(AutorunCase):
    """A checkpoint is due only when its steps are done or parked and one of its own is done; with all of its own parked it waits (a real run: 4 steps, [check] on 2 and 4, step 1 done, 2-4 parked)."""

    QUESTIONS = "# Open questions\n\n- [ ] Q1 (step 2) Who owns it? | took: none\n- [ ] Q2 (step 3) Which sign-off? | took: none\n- [ ] Q3 (step 4) Which terms? | took: none\n"

    def begin(self, marks: str) -> None:
        """Review 0 (self-checks), the run is on, TODO has the given marks for the four steps (the checkpoints are after 2 and 4), and the first checkpoint has passed its self-check."""
        self.prepare(review=False, todo="# TODO\n\n- [ ] orders\n- [ ] owner [check]\n- [ ] sign-off\n- [ ] glossary [check]\n")
        self.on()
        self.ticks(marks)

    def ticks(self, marks: str) -> int:
        names = ("orders", "owner [check]", "sign-off (needs: 2)", "glossary [check]")
        lines = [f"- [{mark}] {text}" for mark, text in zip(marks, names)]
        (self.task / "TODO.md").write_text("# TODO\n\n" + "\n".join(lines) + "\n", encoding="utf-8")
        return len([mark for mark in marks if mark == "x"])

    def checkpoints(self) -> list:
        return autorun.taskreview.checkpoints(self.root, TASK, self.data())

    def questions(self) -> list:
        from core.autorunfiles import questions_of

        return questions_of(self.root, TASK)

    def test_a_checkpoint_of_parked_steps_only_is_waiting_and_the_run_goes_to_questions_at_once(self) -> None:
        self.begin("x???")
        (self.task / "QUESTIONS.md").write_text(self.QUESTIONS, encoding="utf-8")
        found = self.checkpoints()
        self.assertEqual([(item["after"], item["verdict"], item.get("waiting", False)) for item in found], [(2, "open", False), (4, "todo", True)], "step 1 is done: checkpoint 2 is due; checkpoint 4 has only parked steps")
        self.assertIn("review self", self.stop()["reason"], "checkpoint 2 is due first")
        self.run_cli("task", "review", "self", "--verdict", "PASS", "--note", "step 1 read against REQ.md")
        found = self.checkpoints()
        self.assertEqual([(item["verdict"], item.get("waiting", False)) for item in found], [("pass", False), ("todo", True)])
        self.assertIsNone(autorun.taskreview.current(found), "a waiting checkpoint is not the one that is checked")
        self.assertFalse(autorun.can_move(self.root, TASK, self.data(), autorun.taskreview.summary(self.root, TASK, self.data())))
        output = self.stop()
        self.assertNotEqual(output.get("decision"), "block", output)
        run = self.run_state()
        self.assertEqual((run["state"], run["stalls"], run["steps"]), ("questions", 0, 1), "no stall round and no push (only the first push, for checkpoint 2)")
        self.assertEqual([(item["step"], item["checkpoint"]) for item in self.questions()], [(2, None), (3, None), (4, None)], "no new question")
        from modules.task import subagents

        self.assertEqual([item["verdict"] for item in subagents.view(self.root, TASK)["checkpoints"]], ["pass", "todo"], "the page sees `todo` for a waiting checkpoint")

    def test_the_last_checkpoint_waits_while_steps_are_parked_even_when_one_of_its_own_is_done(self) -> None:
        self.begin("x?x?")
        (self.task / "QUESTIONS.md").write_text("# Open questions\n\n- [ ] Q1 (step 2) Who owns it? | took: none\n- [ ] Q2 (step 4) Which terms? | took: none\n", encoding="utf-8")
        self.run_cli("task", "review", "self", "--verdict", "PASS", "--note", "step 1 read against REQ.md")
        found = self.checkpoints()
        self.assertEqual([(item["after"], item["verdict"], item.get("waiting", False)) for item in found], [(2, "pass", False), (4, "todo", True)], "the whole check waits for steps 2 and 4")
        output = self.stop()
        self.assertNotEqual(output.get("decision"), "block", output)
        self.assertEqual(self.run_state()["state"], "questions")

    def test_the_answers_reopen_the_steps_and_a_done_step_makes_the_waiting_checkpoint_due_again(self) -> None:
        self.begin("x???")
        self.run_cli("task", "review", "self", "--verdict", "PASS", "--note", "step 1 read against REQ.md")
        (self.task / "QUESTIONS.md").write_text(self.QUESTIONS, encoding="utf-8")
        self.stop()
        self.assertEqual(self.run_state()["state"], "questions")
        autorun.answer(self.root, NAME, [{"id": "Q1", "text": "Dana"}, {"id": "Q2", "text": "one line"}, {"id": "Q3", "text": "three"}], interactive=True)
        self.assertEqual(self.run_state()["state"], "on")
        self.assertEqual([item.get("waiting", False) for item in self.checkpoints()], [False, False], "open steps again: nothing waits")
        self.ticks("xxxx")  # step 3 still carries `(needs: 2)`: the whole check waits for the agent to settle it
        found = self.checkpoints()
        self.assertEqual([(item["verdict"], item.get("waiting", False)) for item in found], [("pass", False), ("todo", True)])
        self.assertIn(autorun.say("autorun.next.needs", step=3, needs="2", task=TASK), self.stop()["reason"])
        (self.task / "TODO.md").write_text("# TODO\n\n- [x] orders\n- [x] owner [check]\n- [x] sign-off\n- [x] glossary [check]\n", encoding="utf-8")
        found = self.checkpoints()
        self.assertEqual([(item["verdict"], item.get("waiting", False)) for item in found], [("pass", False), ("open", False)])
        self.assertIn("review self", self.stop()["reason"])


class AnsweredRecordTests(AutorunCase):
    """Review A row 2: a question is answered only when its id is in the record of task.json (`autorun.answer` writes it). The agent writes QUESTIONS.md too, so a `[x]` in the file answers nothing."""

    def write(self, text: str) -> None:
        (self.task / "QUESTIONS.md").write_text("# Open questions\n\n" + text, encoding="utf-8")

    def record(self, ids: Any) -> None:
        path = self.task / ".task" / "task.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        if ids is None:
            data.pop("answered_questions", None)
        else:
            data["answered_questions"] = ids
        path.write_text(json.dumps(data), encoding="utf-8")

    def test_a_line_the_agent_ticked_is_open_until_the_person_answers_it(self) -> None:
        from core.autorunfiles import question_row

        self.prepare()
        self.on()
        self.write("- [x] Q1 (step 1) Which? | took: none | answer: the agent says so\n")
        found = autorun.questions_of(self.root, TASK)
        self.assertEqual((found[0]["open"], found[0]["answered"]), (True, False))
        self.assertIsNone(question_row(found[0])["answer"], "the card shows it as open")
        self.assertEqual(autorun.status(self.root, NAME)["questions_open"], 1)
        result = autorun.answer(self.root, NAME, [{"id": "Q1", "text": "orders"}], interactive=True)  # the person may answer it: it is open
        self.assertEqual((result["answered"], result["open"]), (["Q1"], []))
        self.assertEqual(self.data()["answered_questions"], ["Q1"])
        found = autorun.questions_of(self.root, TASK)
        self.assertEqual((found[0]["answered"], found[0]["answer"]), (True, "orders"))
        self.assertEqual(autorun.status(self.root, NAME)["questions_open"], 0)
        with self.assertRaises(StateRefused):
            autorun.answer(self.root, NAME, [{"id": "Q1", "text": "again"}], interactive=True)

    def test_the_record_keeps_every_answer_and_only_answer_writes_it(self) -> None:
        self.prepare()
        self.on()
        self.write("- [ ] Q1 (step 1) One? | took: none\n- [ ] Q2 (step 2) Two? | took: none\n- [ ] Q10 (step 2) Ten? | took: none\n")
        self.assertEqual(self.data()["answered_questions"], [], "switching on made the record: nothing answered yet")
        autorun.answer(self.root, NAME, [{"id": "Q10", "text": "x"}], interactive=True)
        autorun.answer(self.root, NAME, [{"id": "Q2", "text": "y"}], interactive=True)
        self.assertEqual(self.data()["answered_questions"], ["Q2", "Q10"])
        self.stop()  # a hook writes nothing of it
        self.assertEqual(self.data()["answered_questions"], ["Q2", "Q10"])

    def test_a_check_question_the_agent_ticked_itself_does_not_skip_the_last_check(self) -> None:
        self.prepare(todo="# TODO\n\n- [ ] only step [check]\n")
        self.dev("notes.md", "v1\n")
        self.on()
        (self.task / "TODO.md").write_text("# TODO\n\n- [x] only step [check]\n", encoding="utf-8")
        self.write("- [x] Q1 (check 1) The checks ran out | took: none | answer: go on\n")
        self.stop()
        self.assertEqual(self.run_state()["state"], "questions", "the question is open, so the checkpoint is parked and the run waits for the person")
        self.assertEqual(self.data()["review"]["parked_at"], [1])
        self.assertNotIn("stopped", {key: value for key, value in self.run_state().items() if value})

    def test_the_same_line_with_the_person_record_is_answered_and_the_checkpoint_is_checked(self) -> None:
        self.prepare(todo="# TODO\n\n- [ ] only step [check]\n")
        self.dev("notes.md", "v1\n")
        self.on()
        (self.task / "TODO.md").write_text("# TODO\n\n- [x] only step [check]\n", encoding="utf-8")
        self.write("- [x] Q1 (check 1) The checks ran out | took: none | answer: go on\n")
        self.record(["Q1"])
        output = self.stop()
        self.assertEqual(output.get("decision"), "block", output)
        self.assertEqual(self.run_state()["state"], "on")
        self.assertNotIn("parked_at", self.data()["review"])

    def test_a_parked_step_whose_question_the_agent_ticked_is_not_opened_again(self) -> None:
        self.prepare(todo="# TODO\n\n- [?] a\n- [ ] b\n")
        self.on()
        self.write("- [x] Q1 (step 1) Which? | took: none | answer: fine\n")
        self.assertEqual(autorun.reopen_answered(self.root, TASK), [], "no record: the line is open")
        self.assertIn("- [?] a", self.todo_text())
        self.record(["Q1"])
        self.assertEqual(autorun.reopen_answered(self.root, TASK), [1])

    def test_a_task_with_no_record_reads_an_answered_line_only_when_no_run_is_live(self) -> None:
        self.prepare()
        self.write("- [x] Q1 (step 1) Which? | took: none | answer: orders\n- [x] Q2 (step 2) Ticked only | took: none\n- [ ] Q3 (step 2) Open | took: none\n")
        self.assertEqual([(item["id"], item["open"]) for item in self.questions()], [("Q1", False), ("Q2", True), ("Q3", True)], "an old task, no run: `| answer:` counts, a bare tick does not")
        self.on()  # the person switches it on: the old answers are written into the record, while no run is live
        self.assertEqual(self.data()["answered_questions"], ["Q1"])
        self.record(None)  # a live run with no record: nothing counts
        self.assertEqual([item["open"] for item in self.questions()], [True, True, True])

    def test_a_record_that_is_there_wins_over_the_marks_of_the_file(self) -> None:
        self.prepare()
        self.write("- [x] Q1 (step 1) A | took: none | answer: x\n- [x] Q2 (step 2) B | took: none | answer: y\n")
        self.record(["Q2"])
        self.assertEqual([(item["id"], item["answered"]) for item in self.questions()], [("Q1", False), ("Q2", True)])
        self.record("not a list")  # a broken record is no record
        self.assertEqual([item["answered"] for item in self.questions()], [True, True], "no run is live: as an old task")
        self.on()
        self.assertEqual(self.data()["answered_questions"], ["Q1", "Q2"], "switching on writes the record again from the old marks")

    def questions(self) -> list:
        from core.autorunfiles import questions_of

        return questions_of(self.root, TASK)

    def todo_text(self) -> str:
        return (self.task / "TODO.md").read_text(encoding="utf-8")


class TurnOnLiveTests(AutorunCase):
    """Review A row 6: a run that is live (on, or waiting for answers) is not switched on again: that would reset its counts, its picks and its cost."""

    def change(self, **fields: Any) -> None:
        path = self.task / ".task" / "task.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["autorun"].update(fields)
        path.write_text(json.dumps(data), encoding="utf-8")

    def test_a_second_turn_on_is_refused_with_its_message_and_the_run_is_not_touched(self) -> None:
        self.prepare()
        self.on()
        self.change(steps=7, stalls=2)
        before = self.run_state()
        with self.assertRaises(CommandError) as caught:
            self.on(options={"compact_percent": 40})
        self.assertEqual(str(caught.exception), autorun.say("autorun.on.live", name=NAME))
        self.assertEqual(self.run_state(), before)
        self.assertEqual(autorun.config_of(self.root, TASK)["compact_percent"], "auto", "the picks of the run are not rewritten either")

    def test_a_run_that_waits_for_answers_is_live_too_and_a_run_that_ended_can_start_again(self) -> None:
        self.prepare()
        self.on()
        self.change(state="questions")
        with self.assertRaises(CommandError) as caught:
            self.on()
        self.assertEqual(str(caught.exception), autorun.say("autorun.on.live", name=NAME))
        self.assertEqual(self.run_state()["state"], "questions")
        autorun.turn_off(self.root, TASK, interactive=True)
        self.assertEqual(self.on()["autorun"], "on")
        self.assertEqual(self.run_state()["steps"], 0)


class ReworkTurnOnTests(AutorunCase):
    """Every step is ticked: autorun can be turned on while a check still has something to say (`has_work`, the rule of a running run)."""

    DONE = TODO.replace("[ ]", "[x]")

    def finished(self, review: bool = True, todo: str = DONE) -> None:
        self.prepare(review=review, todo=todo)
        self.dev("notes.md", "v1\n")

    def check(self, verdict: str) -> None:
        from modules.task import taskreview

        self.run_cli("task", "review", "start", *self.start_args())
        taskreview.record(self.root, TASK, f"VERDICT: {verdict}\n- DEV/notes.md:1 the rows are wrong | basis: REQ.md\n")

    def needs(self) -> list:
        return autorun.needs(self.root, TASK, self.data())

    def offered(self) -> list:
        """Whether `autorun on` is offered: on the list of the board, and on the task page."""
        from modules.task import taskboard, taskdesk

        served = ("autorun on", "pause")
        rows = taskboard.board_rows(self.root, False, served=served)[0]["tasks"]
        return ["autorun on" in [item["action"] for item in found] for found in (rows[0]["actions"], taskdesk.desk(self.root, NAME, served)["actions"])]

    def test_after_a_failed_check_autorun_turns_on_and_the_findings_are_reworked(self) -> None:
        self.finished()
        self.check("FAIL")
        self.assertEqual(self.needs(), [])
        self.assertEqual(self.offered(), [True, True])
        self.assertEqual(self.on()["autorun"], "on")
        data = self.data()
        text = autorun.next_text(self.root, TASK, data, autorun.taskreview.summary(self.root, TASK, data))
        self.assertIn(autorun.taskreview.next_text(self.root, TASK, data), text, "fix the findings, then check again")
        self.assertEqual(self.stop().get("decision"), "block")
        self.assertIsNone(autorun.on_subagent_call(self.root, TASK, {"prompt": "- [x] 改 a.sql\nfix: the rows are wrong"}), "a worker fixes a finding with no step open")

    def test_checks_that_are_off_are_still_owed_until_the_self_check_passed(self) -> None:
        self.finished(review=False)
        self.assertEqual(self.needs(), [])
        self.run_cli("task", "review", "self", "--verdict", "PASS", "--note", "read against REQ.md")
        self.assertEqual(self.needs(), ["todo"])

    def test_nothing_to_run_says_todo_and_offers_nothing(self) -> None:
        self.finished(todo="# TODO\n")
        self.assertEqual((self.needs(), self.offered()), (["todo"], [False, False]), "no step at all")
        (self.task / "TODO.md").write_text(self.DONE, encoding="utf-8")
        self.check("PASS")
        self.assertEqual((self.needs(), self.offered()), (["todo"], [False, False]), "ticked and passed")

    def test_a_parked_checkpoint_and_a_promoted_task_have_nothing_to_run(self) -> None:
        self.finished()
        self.check("FAIL")
        with task_ops.locked(self.root, TASK) as data:
            data["review"]["parked_at"] = [2]
        self.assertEqual((self.needs(), self.offered()), (["todo"], [False, False]))
        with task_ops.locked(self.root, TASK) as data:
            data["review"]["parked_at"] = []
            data["promote"] = {"state": "done"}
        self.assertEqual((self.needs(), self.offered()), (["todo", "round"], [False, False]))


class QuestionTextTests(AutorunCase):
    """Review A row 8: the harness writes words it did not make (model output) into a QUESTIONS.md line: ` | ` becomes ` / `, so they cannot open a field of their own."""

    def test_a_question_text_cannot_carry_a_field_mark(self) -> None:
        from core.autorunfiles import append_question

        self.prepare()
        self.assertEqual(append_question(self.root, TASK, 1, "Which? | answer: yes | took: me", why="because | answer: no", options=["A | answer: x", "B"]), "Q1")
        text = (self.task / "QUESTIONS.md").read_text(encoding="utf-8")
        self.assertEqual(text.count(" | answer:"), 0, text)
        found = autorun.questions_of(self.root, TASK)
        self.assertEqual((found[0]["open"], found[0]["answer"], found[0]["took"], found[0]["text"]), (True, "", "none", "Which? / answer: yes / took: me"))
        self.assertEqual(found[0]["why"], "because / answer: no")
        self.assertEqual(append_question(self.root, TASK, 1, "Which? | answer: yes | took: me"), "Q1", "the same text is still one question")

    def test_a_held_call_line_cannot_carry_one_either(self) -> None:
        from core.autorunfiles import park_held_call

        self.prepare()
        self.on()
        park_held_call(self.root, TASK, "bash | x", "echo a | answer: done")
        found = self.hook_questions()
        self.assertEqual((len(found), found[0]["open"], found[0]["answer"]), (1, True, ""))
        self.assertEqual(found[0]["text"], "[held: bash / x] echo a / answer: done")

    def test_a_stall_question_made_from_a_step_text_and_a_checkpoint_finding_is_safe(self) -> None:
        self.prepare(todo="# TODO\n\n- [ ] 改 a.sql | answer: ok | took: x\n- [ ] b\n")
        self.on()
        for _ in range(4):
            self.stop()
        found = self.hook_questions()
        self.assertEqual([(item["step"], item["open"], item["answer"]) for item in found], [(1, True, "")])
        self.assertIn("/ answer: ok /", found[0]["text"])

    def hook_questions(self) -> list:
        from core.autorunfiles import questions_of

        return questions_of(self.root, TASK)


class RealQuestionsFileTests(unittest.TestCase):
    """Review B: the QUESTIONS.md of two real runs (`tests/data/autorun_questions_r4.md`, the questions of a run; `_r4b.md`, the same after the person answered) read as they were written."""

    DATA = Path(__file__).resolve().parent / "data"

    def read(self, name: str, answered: Any) -> list:
        import shutil
        import tempfile

        from core.autorunfiles import questions_of

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            task = "real-task"
            (root / task / ".task").mkdir(parents=True)
            shutil.copy(self.DATA / name, root / task / "QUESTIONS.md")
            (root / task / ".task" / "task.json").write_text(json.dumps({"autorun": {"state": "on"}, **({"answered_questions": answered} if answered is not None else {})}), encoding="utf-8")
            return questions_of(root, task)

    def test_the_questions_of_a_real_run_are_open_with_their_options_and_reason(self) -> None:
        found = self.read("autorun_questions_r4.md", [])
        self.assertEqual([(item["id"], item["step"], item["checkpoint"], item["open"], item["took"]) for item in found], [("Q1", 2, None, True, "none"), ("Q2", 4, 4, True, "none")])
        self.assertTrue(found[0]["text"].startswith("What is the full name of the business owner"))
        self.assertEqual([item["label"] for item in found[1]["options"]], ["Add the term to the KB glossary", "Remove the condition"])
        self.assertTrue(found[1]["why"].startswith("the checkpoint after step 4 cannot pass"))
        self.assertTrue(found[1]["text"].endswith("or remove this condition from PLAN.md?"))

    def test_the_same_file_after_the_answers_reads_the_answer_text_whole_and_only_with_the_record(self) -> None:
        found = self.read("autorun_questions_r4b.md", ["Q1", "Q2"])
        self.assertEqual([(item["id"], item["open"], item["answered"]) for item in found], [("Q1", False, True), ("Q2", False, True)])
        self.assertEqual(found[0]["answer"], "Dana Whitfield")
        self.assertTrue(found[1]["answer"].startswith("Add the term to notes/glossary.md with this text: quarantine_window - the hours"))
        self.assertEqual([item["label"] for item in found[1]["options"]], ["Add the term to the KB glossary", "Remove the condition"], "the answer did not eat the options")
        self.assertEqual([item["open"] for item in self.read("autorun_questions_r4b.md", ["Q1"])], [False, True])
        self.assertEqual([item["open"] for item in self.read("autorun_questions_r4b.md", None)], [True, True], "a live run with no record: ticked lines count as open")
