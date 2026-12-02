"""autorun (M13-1, beta): a person turns it on; the Stop hook pushes the agent on until a fact says stop."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
from unittest import mock
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Optional

import support  # noqa: F401  (puts the engine on sys.path)
from core import setup, tasks
from modules.task import autorun, subagents, task as task_ops, tasklife, thinkfacts
from modules.task.common import CommandError
from support import payload, pre_tool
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

    def pass_review(self) -> None:
        """One check that passed on the result as it is now."""
        from modules.task import taskreview

        self.run_cli("task", "review", "start")
        taskreview.record(self.root, TASK, "VERDICT: PASS\n")


class TurnOnTests(AutorunCase):
    def test_it_is_the_persons_and_the_agent_cannot_run_it(self) -> None:
        self.prepare()
        self.assertIn("只能由用户", self.refused("task", "autorun", "on"))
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
        pushed = self.stop()  # the only step is parked, a checkpoint is left: the agent is sent to the check
        self.assertEqual(pushed.get("decision"), "block", pushed)
        self.assertIn("独立检查还没通过", pushed["reason"])
        self.assertEqual(self.run_state()["state"], "on")
        self.dev("notes.md", "v1\n")
        self.pass_review()
        self.assertNotEqual(self.stop().get("decision"), "block")
        self.assertEqual(self.run_state()["state"], "questions", "no step can move and a question is open")
        self.assertIsNone(self.run_state()["stopped"])
        self.assertIsNone(autorun.on_stop(self.root, TASK), "nothing is pushed in that state")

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
            self.run_cli("task", "review", "start")
            taskreview.record(self.root, TASK, "VERDICT: FAIL\n- DEV/notes.md:1 the rows are wrong | basis: REQ.md\n")
        output = self.stop()
        self.assertEqual(output.get("decision"), "block", output)
        self.assertIn("「second」", output["reason"], "the barrier is gone: the step after the checkpoint is handed out")
        self.assertEqual(self.data()["review"]["parked_at"], [1])
        found = self.questions()
        self.assertEqual([(item["step"], item["checkpoint"], item["took"]) for item in found], [(1, 1, "none")])
        self.assertEqual(found[0]["text"], autorun.say("autorun.question.checks", after=1, finding="DEV/notes.md:1 the rows are wrong | basis: REQ.md"))
        self.assertEqual(autorun.taskreview.checkpoints(self.root, TASK, self.data())[0]["verdict"], "parked")
        self.assertEqual(self.run_state()["state"], "on")
        self.stop(stop_hook_active=True)
        self.assertEqual(len(self.questions()), 1, "the same checkpoint is parked once")

    def test_a_self_check_that_ran_out_is_parked_the_same_way(self) -> None:
        self.prepare(review=False, todo="# TODO\n\n- [x] first [check]\n- [ ] second\n")
        self.on()
        for number in range(3):  # 1 + 2
            self.run_cli("task", "review", "self", "--verdict", "FAIL", "--note", f"the rows are wrong {number}")
        output = self.stop()
        self.assertEqual(output.get("decision"), "block", output)
        self.assertIn("「second」", output["reason"])
        self.assertEqual(self.questions()[0]["text"], autorun.say("autorun.question.checks", after=1, finding="the rows are wrong 2"))

    def test_the_checks_ran_out_with_autorun_off_still_stops_as_before(self) -> None:
        from modules.task import taskreview

        self.prepare()
        self.dev("notes.md", "v1\n")
        self.tick(2)
        for _ in range(3):  # n + 2
            self.run_cli("task", "review", "start")
            taskreview.record(self.root, TASK, "VERDICT: FAIL\n- DEV/notes.md:1 x | basis: REQ.md\n")
        self.assertEqual(autorun.on_stop(self.root, TASK), None)  # not in autorun: nothing is written
        self.assertNotIn("parked_at", self.data()["review"])
        self.assertEqual(self.questions(), [])
        self.assertTrue(self.refused("task", "review", "start"), "the limit refuses a new check: the person decides (More checks / Waive checks)")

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
        self.assertEqual(autorun.STOPS, ("done", "budget", "integrity", "person", "agent", "error"))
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

    def test_open_step_then_review_then_questions_then_parked(self) -> None:
        self.prepare(todo="# TODO\n\n- [x] a\n- [?] b\n- [ ] c\n")
        self.dev("notes.md", "v1\n")
        (self.task / "QUESTIONS.md").write_text("# Open questions\n\n- [ ] Q1 (step 2) which? | took: none\n- [ ] Q2 (step 1) sure? | took: yes\n", encoding="utf-8")
        self.assertIn("「c」", self.text())  # an open step comes first
        (self.task / "TODO.md").write_text("# TODO\n\n- [x] a\n- [?] b\n- [x] c\n", encoding="utf-8")
        self.assertIn("独立检查还没通过", self.text())  # the check comes before the questions: a question never holds it back
        self.pass_review()
        text = self.text()
        self.assertIn("Q1", text)
        self.assertIn("Q2", text)  # one ask for all of them
        (self.task / "QUESTIONS.md").write_text("# Open questions\n\n- [x] Q1 (step 2) which? | took: none | answer: orders\n", encoding="utf-8")
        self.assertIn("[?]", self.text())  # parked, answered: back to `[ ]`
        (self.task / "TODO.md").write_text("# TODO\n\n- [x] a\n- [x] b\n- [x] c\n", encoding="utf-8")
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

    def test_a_parked_step_before_the_checkpoint_does_not_hold_the_barrier_back(self) -> None:
        self.prepare(todo=self.TODO)
        self.dev("notes.md", "v1\n")
        self.todo("?", " ", " ")
        self.assertIn("review start --checkpoint 1", self.text())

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

    def test_an_earlier_checkpoint_with_its_checks_used_up_is_no_stop_and_no_barrier(self) -> None:
        """`review` is not a stop reason any more: `fact_reason` says nothing, the checkpoint is parked (`park_checkpoints`) and the steps after it are handed out."""
        self.prepare(todo=self.TODO)
        self.on()
        self.todo("x", " ", " ")
        self.dev("notes.md", "v1\n")
        for _ in range(3):
            self.run_cli("task", "review", "start")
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

    def test_4_the_model_must_be_allowed_and_must_be_passed(self) -> None:
        self.prepare()
        self.on(options=self.OPTIONS)
        self.assertIn("m-mid, m-big", self.call(model="m-other"))
        self.assertIn("m-mid", self.call())
        self.assertIsNone(self.call(model="m-big"))
        self.assertEqual(self.run_state()["worker_calls"], 1)

    def test_a_worker_pick_of_auto_lets_any_worker_model_through(self) -> None:
        self.prepare(todo="# TODO\n\n- [ ] a (model: m-big)\n- [ ] b\n")
        self.cost_optimization(True)
        self.on()
        self.assertEqual(autorun.config_of(self.root, TASK)["worker"], {"default": "auto", "allowed": []})
        self.assertIsNone(self.call(model="m-anything"), "the model routing picks it: nothing is checked here")
        self.assertIsNone(self.call(), "and no default has to be passed")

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
        self.assertIn("[?]", self.call(model="m-mid"))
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
