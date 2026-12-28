"""autorun, step 3: the worker call and its ledger, the Stop hook's count, the question tool, the write limits, the held calls of the worker."""

from __future__ import annotations

import json
from pathlib import Path
from unittest import mock
from typing import Any, Dict, List, Optional

import support  # noqa: F401  (puts the engine on sys.path)
from core import messages, toolpacks
from core.state import update_state
from modules.task import autorun, autorun_board, subagents, task as task_ops, tasklife
from support import payload, post_tool, pre_tool, subagent_start, subagent_stop
from taskcase import NAME, SESSION, TASK
from test_autorun import AutorunCase
from test_autorun_spend import Home

CHILD = "child-worker"
# Copied from a real run (Copilot CLI 1.0.118, 2026-12-01, `events-dae9f189.jsonl`): the Agent tool's ids and its "started in background" result, a usage row and a subagent.started row.
# In API key mode the row has no `copilotUsage`: `priced` gives it the one thing a Copilot plan adds, so that `call_nano` finds a price.
TOOLS = ("toolu_017mmBbBVRxkoFw1FZzg9xxN", "toolu_01Jo9zJMBYAShpJ68NS1bXba", "toolu_01SpikeThirdCallXXXXXX")
AGENTS = ("ffae4f60-943b-409e-a6d6-dbefaa9f9bee", "e5e47386-20ab-4303-a3ef-35c2edea2a1a")
BACKGROUND = "Agent started in background with agent_id: {agent}. You'll be notified when it completes. Tell the user you're waiting and end your response, or continue unrelated work until notified."
USAGE_ROW = {
    "type": "session.usage_record",
    "data": {"apiCallIdFromUsageId": True, "usage": {
        "accounting": {"sourceSessionId": "dae9f189-7d3e-446d-a176-d1252d403f58", "sequence": 1, "usageId": "msg_011ChbsEoJCfkV8BMzumZpDV"}, "model": "claude-haiku-5-5", "initiator": "agent",
        "aiCreditsStatus": "unavailable", "cost": 0.0, "duration": 2017, "inputTokens": 35529, "outputTokens": 322, "finishReason": "tool_calls", "interactionType": "conversation-agent"}},
    "id": "48fb044b-e1bb-47c7-b6ef-8e94a836d084", "timestamp": "2026-12-01T23:23:22.740Z",
}
STARTED_ROW = {
    "type": "subagent.started", "data": {"toolCallId": TOOLS[0], "agentName": "worker", "agentDisplayName": "worker", "agentType": "worker", "executionMode": "background"},
    "agentId": AGENTS[0], "id": "b893e0ce-dcc5-41c6-88e3-8cbb38661984", "timestamp": "2026-12-01T23:23:31.208Z",
}


def priced(credits: float, agent: str = "") -> str:
    row = json.loads(json.dumps(USAGE_ROW))
    row["data"]["usage"]["copilotUsage"] = {"totalNanoAiu": int(credits * 1_000_000_000)}
    if agent:
        row["agentId"] = agent
    return json.dumps(row) + "\n"


def worker_started(agent: str, tool: str) -> str:
    row = json.loads(json.dumps(STARTED_ROW))
    row["agentId"], row["data"]["toolCallId"] = agent, tool
    return json.dumps(row) + "\n"
WORKER = {"agent_type": "worker", "prompt": "改 a.sql: 照 PLAN 的第 1 节做"}
ASK = {"question": "Which table?"}


class HookCase(AutorunCase):
    def child(self) -> None:
        """A subagent session of the task, as a worker is."""
        self.hook(payload("UserPromptSubmit", CHILD, prompt="x"))
        update_state(self.root, "vscode", CHILD, lambda state: state.update(parent_session_id=SESSION, active_task=self.session_state(SESSION)["active_task"]))

    def call(self, **given: Any) -> Dict[str, Any]:
        return self.hook(pre_tool(SESSION, "Agent", dict(WORKER, **given)))

    def end(self, message: str = "改了 DEV/a.sql", **fields: Any) -> Dict[str, Any]:
        data = subagent_stop(SESSION, "worker", message=message)
        data.update(fields)
        return self.hook(data)

    def ledger(self) -> List[Dict[str, Any]]:
        return autorun.ledger_read(self.root, TASK)

    def change(self, **fields: Any) -> None:
        path = self.task / ".task" / "task.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["autorun"].update(fields)
        path.write_text(json.dumps(data), encoding="utf-8")

    def snapshot(self) -> Dict[str, Any]:
        return {str(path.relative_to(self.task)): (path.stat().st_mtime_ns, path.stat().st_size) for path in sorted(self.task.rglob("*")) if path.is_file() and path.name != "task.json"}  # task.json: the marks of a Stop or an ask are old rules

    def write(self, relative: str, text: str = "x\n", session: str = SESSION) -> Dict[str, Any]:  # type: ignore[override]
        return self.edit(f"{TASK}/{relative}", session)


class WorkerCallTests(HookCase):
    def test_the_worker_is_refused_when_autorun_is_off(self) -> None:
        self.prepare()
        out = self.call()
        self.assertEqual(self.decision(out), "deny")
        self.assertEqual(self.reason(out), autorun.say("subagents.deny.off"))
        self.assertEqual(self.ledger(), [])

    def test_an_allowed_call_writes_the_start_line(self) -> None:
        self.prepare()
        self.on()
        self.assertEqual(self.call(model="m"), {})
        start = self.ledger()[0]
        self.assertEqual((start["event"], start["call"], start["step"], start["model"], start["session"]), ("start", 1, 1, "m", SESSION))
        self.assertEqual(start["text"], "改 a.sql")
        self.assertEqual(self.run_state()["worker_calls"], 1)

    def test_a_second_worker_while_one_runs_is_refused_until_the_first_ends(self) -> None:
        """One worker at a time (2026-12-01): the second call is a deny that says to wait; the end of the first (SubagentStop, or the end or failure of its tool call) lets the next through."""
        self.prepare()
        self.on()
        self.assertEqual(self.call(model="m"), {})
        out = self.call(model="m")
        self.assertEqual(self.decision(out), "deny")
        self.assertEqual(self.reason(out), autorun.say("autorun.deny.busy"))
        self.assertEqual([row["event"] for row in self.ledger()], ["start"])  # the refused call opens no line
        self.end()
        self.assertEqual(self.call(model="m"), {})
        self.hook(payload("PostToolUseFailure", SESSION, tool_name="Agent", tool_input=dict(WORKER, model="m"), error="failed to start"))  # the call failed with no SubagentStop
        self.assertEqual(self.call(model="m"), {})
        self.hook(post_tool(SESSION, "Agent", dict(WORKER, model="m")))  # the end of the tool call
        self.assertNotIn("worker_open", self.run_state())  # (a fourth call would meet the stall rule: three calls with no tick)

    def test_a_call_for_a_step_after_an_unpassed_checkpoint_is_denied_with_its_name_and_a_call_before_it_is_not(self) -> None:
        self.prepare(todo="# TODO\n\n- [x] 改 a.sql [check]\n- [ ] 写测试说明\n- [ ] 收尾\n")
        self.on()
        out = self.call(prompt="写测试说明: 第 2 步")
        self.assertEqual(self.decision(out), "deny")
        self.assertIn("第 1 步后的检查点", self.reason(out))
        self.assertIn("review start --checkpoint 1", self.reason(out))
        self.assertEqual((self.ledger(), self.run_state()["state"]), ([], "on"), "no start line, and the run goes on")
        self.assertEqual(self.call(prompt="改 a.sql 再看一遍"), {})
        self.assertEqual(self.ledger()[0]["step"], 1)

    def test_a_call_with_no_model_runs_on_the_model_the_run_wants(self) -> None:
        """2026-12-18 (five real runs on Copilot CLI): the first worker call of a run came before any push, and three named no model and were refused once. Now the hook puts in the
        model the old refusal named (the step's own `(model: x)` first, else the person's default) and Copilot runs the call on it (`modifiedArgs`); the ledger keeps that model."""
        self.prepare(todo="# TODO\n\n- [ ] 改 a.sql\n- [ ] 写测试说明 (model: m-big)\n")
        self.on(options={"worker": {"default": "m-mid"}})
        self.assertEqual(self.call(), {"modifiedArgs": dict(WORKER, model="m-mid")}, "every argument the agent sent stays, the model is added")
        self.assertEqual(self.ledger()[0]["model"], "m-mid")
        busy = self.call()
        self.assertEqual(self.decision(busy), "deny")
        self.assertNotIn("modifiedArgs", busy, "a refused call gets no new arguments")
        self.end()
        second = dict(WORKER, prompt="写测试说明: 第 2 步")
        self.assertEqual(self.call(prompt=second["prompt"]), {"modifiedArgs": dict(second, model="m-big")}, "the step's own model wins")
        self.assertEqual([row["model"] for row in self.ledger() if row["event"] == "start"], ["m-mid", "m-big"])
        self.end()
        self.assertEqual(self.call(prompt=second["prompt"], model="m-big"), {}, "a call that names the model is left as it is")

    def test_the_line_of_each_prompt_names_the_model_of_the_first_open_step(self) -> None:
        self.prepare(todo="# TODO\n\n- [ ] 改 a.sql\n- [ ] 写测试说明 (model: m-big)\n")
        self.on(options={"worker": {"default": "m-mid"}})
        text = self.context(self.hook(payload("UserPromptSubmit", SESSION, prompt="/harness-autorun")))
        self.assertIn(autorun.say("autorun.inject.model", model="m-mid"), text)
        (self.task / "TODO.md").write_text("# TODO\n\n- [x] 改 a.sql\n- [ ] 写测试说明 (model: m-big)\n", encoding="utf-8")
        text = self.context(self.hook(payload("UserPromptSubmit", SESSION, prompt="go on")))
        self.assertIn(autorun.say("autorun.inject.model", model="m-big"), text)
        self.assertNotIn("m-mid", text)
        autorun.turn_off(self.root, TASK, interactive=True)
        self.prepare()
        self.cost_optimization(True)
        self.on()  # `auto` and no picks (a run started from the terminal): no model is known before the call, and the hook puts the routing's pick in then
        text = self.context(self.hook(payload("UserPromptSubmit", SESSION, prompt="/harness-autorun")))
        self.assertIn(autorun.say("autorun.inject", step=0, task=TASK).split(" (")[0], text)
        self.assertNotIn(autorun.say("autorun.inject.model", model="").split('"')[0], text)

    def test_a_step_not_in_the_prompt_is_null(self) -> None:
        self.prepare()
        self.on()
        self.call(prompt="do something")
        self.assertIsNone(self.ledger()[0]["step"])

    def test_a_refusal_is_a_deny_with_the_text_and_does_not_end_the_run(self) -> None:
        self.prepare()
        self.on(options={"worker": {"default": "m-mid"}})
        out = self.call(model="m-other")
        self.assertEqual(self.decision(out), "deny")
        self.assertIn("m-mid", self.reason(out))
        self.assertNotIn("modifiedArgs", out, "a refused call gets no new arguments")
        self.assertEqual(self.ledger(), [])
        self.assertEqual(self.run_state()["state"], "on")
        row = [item for item in self.session_log(SESSION) if item.get("tool_name") == "Agent"][-1]
        self.assertEqual(row["kind"], "autorun-call")

    def test_a_fact_that_ends_the_run_is_a_deny_too(self) -> None:
        self.prepare()
        self.on()
        self.write_plan("# 另一份计划\n")
        out = self.call()
        self.assertIn("运行结束", self.reason(out))
        self.assertEqual(self.run_state()["state"], "off")

    def test_the_reviewer_rules_stay(self) -> None:
        self.prepare()
        self.on()
        out = self.hook(pre_tool(SESSION, "Agent", {"agent_type": "reviewer", "prompt": "x"}))
        self.assertEqual(self.decision(out), "deny")  # no check is open
        out = self.hook(pre_tool(SESSION, "Agent", {"agent_type": "other", "prompt": "x"}))
        self.assertEqual(self.decision(out), "deny")


class LedgerEndTests(HookCase):
    def results(self) -> List[str]:
        return [row["result"] for row in self.ledger() if row["event"] == "end"]

    def test_done_parked_and_failed(self) -> None:
        self.prepare()
        self.on()
        for message, fields in (
            ("改了 DEV/a.sql", {}),
            ("QUESTION: 来源表是哪张？ | took: none", {}),
            ("QUESTION: 要保留旧列吗？ | took: 保留了", {}),
            ("", {"stop_reason": "error"}),
        ):
            self.tick(0)
            self.change(calls_since_tick=0)
            self.assertEqual(self.call(), {})
            self.end(message, **fields)
        self.assertEqual(self.results(), ["done", "parked", "done", "failed"])
        end = [row for row in self.ledger() if row["event"] == "end"][0]
        self.assertEqual((end["call"], end["credits"], end["files"], end["denied"], end["held"]), (1, None, [], 0, 0))

    def test_the_reply_is_read_from_response_and_took_none_with_words_after_it_parks(self) -> None:
        self.prepare()
        self.on()
        for fields in ({"response": "QUESTION: Can the tools be enabled? | took: none. I changed no files."}, {"response": "QUESTION: keep? | took: none of the columns, kept the rest"}):
            self.tick(0)
            self.change(calls_since_tick=0)
            self.call()
            data = subagent_stop(SESSION, "worker", message="")
            data.pop("last_assistant_message")
            data.pop("stop_reason")
            data.update(fields, stopReason="end_turn")
            self.hook(data)
        self.assertEqual(self.results(), ["parked", "done"])

    def test_a_file_written_through_the_terminal_or_an_edit_of_an_old_file_is_in_the_end_line(self) -> None:
        self.prepare()
        self.on()
        (self.task / "DEV").mkdir(exist_ok=True)
        (self.task / "DEV" / "old.md").write_text("one\n", encoding="utf-8")
        self.call()
        (self.task / "DEV" / "old.md").write_text("one\ntwo\n", encoding="utf-8")  # `cat >>`: no write hook
        (self.task / "DEV" / "new.md").write_text("n\n", encoding="utf-8")
        (self.task / "QUESTIONS.md").write_text("# Open questions\n", encoding="utf-8")  # bookkeeping: not a result
        self.end()
        end = [row for row in self.ledger() if row["event"] == "end"][0]
        self.assertEqual(sorted(end["files"]), ["DEV/new.md", "DEV/old.md"])

    def test_an_end_without_a_start_or_for_another_agent_writes_nothing(self) -> None:
        self.prepare()
        self.on()
        self.end()
        self.assertEqual(self.ledger(), [])
        self.call()
        self.hook(subagent_stop(SESSION, "reviewer", message="x"))
        self.assertEqual(self.results(), [])

    def test_the_files_and_the_refused_calls_of_the_worker_are_in_the_end_line(self) -> None:
        self.prepare()
        self.on()
        self.call()
        self.child()
        self.assertEqual(self.write("DEV/a.sql", session=CHILD), {})
        data = post_tool(CHILD, "Write", {"path": f"{TASK}/DEV/a.sql", "file_text": "x"})
        data["cwd"] = str(self.root)
        self.hook(data)
        self.assertEqual(self.decision(self.write("TODO.md", session=CHILD)), "deny")  # counted, but not a question
        self.assertEqual(self.decision(self.write("../../../../.harness/policies/gate.json", session=CHILD)), "deny")
        self.end()
        end = [row for row in self.ledger() if row["event"] == "end"][0]
        self.assertEqual((end["files"], end["denied"], end["held"]), (["DEV/a.sql"], 2, 0))

    def test_the_end_of_a_call_is_never_an_error_for_a_bad_ledger(self) -> None:
        self.prepare()
        self.on()
        (self.task / ".task" / "autorun-run.jsonl").write_text("not json\n", encoding="utf-8")
        self.assertEqual(self.end(), {})


class HaltTests(HookCase):
    """K1 (walk of 2026-12-21): a person's Stop (`autorun.halt`, both Stop buttons of the board) refuses every tool call of a subagent of the task until the main chat's next turn, asks the extension to cancel
    the running subagents, and a worker that ends meanwhile is `stopped`, not `done`."""

    def running(self) -> None:
        self.prepare()
        self.on()
        self.assertEqual(self.call(), {})
        self.child()

    def test_a_subagent_tool_call_after_a_stop_is_refused_and_asks_the_extension_to_cancel_it(self) -> None:
        self.running()
        self.assertNotIn("permissionDecision", self.hook(pre_tool(CHILD, "Bash", {"command": "echo before"})))
        autorun.halt(self.root, TASK)
        out = self.hook(pre_tool(CHILD, "Bash", {"command": "echo after"}))
        self.assertEqual((out.get("permissionDecision"), out.get("harnessStopWorkers")), ("deny", True))
        self.assertIn("STOPPED", out["permissionDecisionReason"])
        main = self.hook(pre_tool(SESSION, "Bash", {"command": "echo main"}))
        self.assertNotIn("harnessStopWorkers", main)  # the main chat is no subagent: its Stop is Copilot's own

    def test_the_page_says_stopping_until_the_stopped_worker_has_ended(self) -> None:
        self.running()
        self.assertIsNone(autorun.stopping(self.data()))
        self.assertIsNone(autorun.halt_shown(self.data()))
        autorun.halt(self.root, TASK)
        data = self.data()
        self.assertEqual(autorun.stopping(data), {"step": 1})
        self.assertTrue(autorun.halt_shown(data)["stopping"])
        self.assertEqual(autorun_board.card(self.root, TASK)["stopping"], {"step": 1})
        data["waiting"] = {"why": "cancelled", "since": "2026-12-21T10:00:00+00:00"}
        found = tasklife.waiting(self.root, TASK, data)
        self.assertEqual((found["why"], found["kind"]), ("cancelled", "stopping"))
        self.assertEqual(tasklife.waiting_text(data, found["why"], found["kind"]), messages.text("task.waiting.cancelled.stopping"))
        self.end("DONE: x")
        after = self.data()
        self.assertEqual((autorun.stopping(after), autorun.halt_shown(after)["stopping"]), (None, False))
        after["waiting"] = data["waiting"]
        found = tasklife.waiting(self.root, TASK, after)
        self.assertEqual(tasklife.waiting_text(after, found["why"], found["kind"]), messages.text("task.waiting.cancelled"))

    def test_the_worker_that_ends_after_the_stop_is_stopped_not_done(self) -> None:
        self.running()
        autorun.halt(self.root, TASK)
        self.end("DONE: 改了 DEV/a.sql")
        self.assertEqual([row["result"] for row in self.ledger() if row["event"] == "end"], ["stopped"])

    def test_the_next_turn_of_the_main_chat_ends_the_stop(self) -> None:
        self.running()
        autorun.halt(self.root, TASK)
        self.hook(payload("UserPromptSubmit", SESSION, prompt="go on"))
        self.assertTrue(self.data()["halt"].get("lifted"))
        self.assertNotIn("permissionDecision", self.hook(pre_tool(CHILD, "Bash", {"command": "echo again"})))  # a subagent with no id cannot be told apart: it runs

    def data(self) -> Dict[str, Any]:
        return json.loads((self.task / ".task" / "task.json").read_text(encoding="utf-8"))

    def cli_call(self, agent: str, command: str = "echo") -> Dict[str, Any]:
        """A subagent's tool call as Copilot CLI sends it: the parent's session id, and the agent's id."""
        return self.hook(dict(pre_tool(SESSION, "Bash", {"command": command}), agent_id=agent, agent_type="worker"))

    def test_on_copilot_cli_a_call_that_names_its_agent_is_a_subagent_call(self) -> None:  # review of fix/stop-stops-worker: the CLI gives the parent's session id
        self.prepare()
        self.on()
        self.assertNotIn("permissionDecision", self.cli_call("agent-1"))
        autorun.halt(self.root, TASK)
        out = self.cli_call("agent-1")
        self.assertEqual((out.get("permissionDecision"), out.get("harnessStopWorkers")), ("deny", True))
        self.assertNotIn("permissionDecision", self.hook(pre_tool(SESSION, "Bash", {"command": "echo main"})))  # the main chat's own call names no agent

    def test_after_the_person_starts_again_a_worker_of_before_the_stop_stays_refused_and_a_new_one_runs(self) -> None:
        self.prepare()
        self.on()
        self.assertNotIn("permissionDecision", self.cli_call("old"))
        autorun.halt(self.root, TASK)
        self.hook(payload("UserPromptSubmit", SESSION, prompt="go on"))  # typed while the old worker was still thinking
        self.assertEqual(self.cli_call("old").get("permissionDecision"), "deny")
        self.hook(dict(subagent_start(SESSION, "worker"), agent_id="new"))
        self.assertNotIn("permissionDecision", self.cli_call("new"))
        self.assertEqual(self.cli_call("old").get("permissionDecision"), "deny")

    def test_a_cancelled_worker_with_no_subagent_stop_holds_no_new_worker_back(self) -> None:  # rig 2026-12-21: Copilot CLI sends no SubagentStop for a subagent the extension cancelled
        self.prepare()
        self.on()
        self.assertEqual(self.call(model="m"), {})
        self.hook(dict(subagent_start(SESSION, "worker"), agent_id="old"))
        autorun.halt(self.root, TASK)
        self.assertTrue(self.cli_call("old").get("harnessStopWorkers"))
        self.assertEqual([row["result"] for row in self.ledger() if row["event"] == "end"], ["stopped"])
        self.hook(payload("UserPromptSubmit", SESSION, prompt="go on"))
        self.assertEqual(self.call(model="m"), {}, "the new worker runs")

    def test_started_again_before_the_old_worker_made_a_call_the_new_worker_runs_and_is_not_cancelled(self) -> None:
        self.prepare()
        self.on()
        self.assertEqual(self.call(model="m"), {})
        self.hook(dict(subagent_start(SESSION, "worker"), agent_id="old"))
        autorun.halt(self.root, TASK)
        self.hook(payload("UserPromptSubmit", SESSION, prompt="go on"))
        self.assertEqual(self.call(model="m"), {})
        self.hook(dict(subagent_start(SESSION, "worker"), agent_id="new"))
        out = self.cli_call("old")
        self.assertEqual(out.get("permissionDecision"), "deny")
        self.assertNotIn("harnessStopWorkers", out)  # the cancel would take the new worker too
        self.assertEqual([call["agent"] for call in self.run_state()["calls"].values()], ["new"])

    def test_picking_the_task_up_in_a_chat_lifts_the_stop(self) -> None:  # a new chat after a Stop: its first prompt came before the task was its own
        from modules.task import task as task_ops

        self.prepare()
        autorun.halt(self.root, TASK)
        self.hook(payload("UserPromptSubmit", "another-chat", prompt="go on with the task"))  # the first prompt: the chat holds no task yet, so it cannot lift the stop
        self.assertFalse(self.data()["halt"].get("lifted"))
        task_ops.attach(self.root, NAME, "another-chat")
        self.assertTrue(self.data()["halt"].get("lifted"))

    def test_opening_the_task_again_after_the_restart_ends_no_running_worker(self) -> None:  # review: a lifted halt stays in task.json
        from modules.task import task as task_ops

        self.prepare()
        self.on()
        autorun.halt(self.root, TASK)
        self.hook(payload("UserPromptSubmit", SESSION, prompt="go on"))
        self.assertEqual(self.call(model="m"), {})
        self.hook(dict(subagent_start(SESSION, "worker"), agent_id="new"))
        task_ops.attach(self.root, NAME, SESSION)
        self.assertEqual([call["agent"] for call in self.run_state()["calls"].values()], ["new"])
        self.assertEqual([row for row in self.ledger() if row["event"] == "end"], [])

    def test_an_old_worker_whose_call_took_hours_is_still_refused_after_the_restart(self) -> None:
        self.prepare()
        self.on()
        autorun.halt(self.root, TASK)
        self.hook(payload("UserPromptSubmit", SESSION, prompt="go on"))
        path = self.task / ".task" / "task.json"
        data = self.data()
        data["halt"]["lifted"] = "2020-01-01T00:00:00+00:00"
        path.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(self.cli_call("old").get("permissionDecision"), "deny")

    def test_a_subagent_prompt_that_names_its_agent_does_not_lift_the_stop(self) -> None:
        self.prepare()
        autorun.halt(self.root, TASK)
        self.hook(dict(payload("UserPromptSubmit", SESSION, prompt="the call message"), agent_id="old", agent_type="worker"))
        self.assertTrue(autorun.standing(self.data()))

    def test_a_reply_that_ends_with_stopped_is_stopped(self) -> None:  # a refused worker ends its reply as told, whichever hook records the end
        self.assertEqual(autorun.reply_result("Wrote a.sql.\nSTOPPED\n"), "stopped")
        self.assertEqual(autorun.reply_result("STOPPED the job, then wrote a.sql"), "done")

    def test_a_stop_that_does_not_go_out_puts_the_halt_back_as_it_was(self) -> None:
        self.prepare()
        before = autorun.halt(self.root, TASK)
        autorun.restore(self.root, TASK, before)
        self.assertNotIn("halt", self.data())
        autorun.halt(self.root, TASK)
        kept = self.data()["halt"]
        autorun.restore(self.root, TASK, autorun.halt(self.root, TASK))
        self.assertEqual(self.data()["halt"], kept)

    def test_a_question_of_the_person_does_not_end_the_stop_and_a_subagent_prompt_does_not_either(self) -> None:
        self.running()
        autorun.halt(self.root, TASK)
        self.hook(payload("UserPromptSubmit", CHILD, prompt="x"))
        self.assertEqual(self.hook(pre_tool(CHILD, "Bash", {"command": "echo"})).get("permissionDecision"), "deny")


class ParallelWorkerTests(HookCase):
    """Several workers at once (the task's workers switch, with autorun on), as the Copilot CLI runs them: each call returns at once with its subagent's id, and each subagent has a session and a Stop of its own."""

    PROMPTS = ("改 a.sql: 照 PLAN 的第 1 节做", "写测试说明: 照 PLAN 的第 2 节做")

    def start(self, parallel: int = 2) -> None:
        self.prepare()
        subagents.set_by_person(self.root, NAME, workers=parallel, interactive=True)
        self.on()

    def call_tool(self, number: int, **given: Any) -> Dict[str, Any]:
        data = pre_tool(SESSION, "Agent", dict(WORKER, prompt=self.PROMPTS[number], **given))
        data["tool_use_id"] = TOOLS[number]
        return self.hook(data)

    def background(self, number: int) -> None:
        """The main chat's PostToolUse of call `number`: the result names the subagent, the subagent runs on."""
        data = post_tool(SESSION, "Agent", dict(WORKER, prompt=self.PROMPTS[number]), BACKGROUND.format(agent=AGENTS[number]))
        data["tool_use_id"] = TOOLS[number]
        self.hook(data)

    def child_of(self, number: int, parent: bool = True) -> str:
        """The subagent session of call `number`: its first prompt is the call message, then it is linked to its parent."""
        session = AGENTS[number]
        self.hook(payload("UserPromptSubmit", session, prompt=self.PROMPTS[number]))
        update_state(self.root, "vscode", session, lambda state: state.update(parent_session_id=SESSION, active_task=self.session_state(SESSION)["active_task"]))
        return session

    def child_stop(self, number: int, message: str = "改了 DEV/a.sql") -> Dict[str, Any]:
        data = payload("Stop", AGENTS[number], last_assistant_message=message, stop_reason="end_turn")
        return self.hook(data)

    def two_running(self, begun: bool = False) -> None:
        if not begun:
            self.start()
        for number in (0, 1):
            self.assertEqual(self.call_tool(number, model="m"), {})
            self.background(number)
            self.child_of(number)

    def ends(self) -> Dict[int, Dict[str, Any]]:
        return {row["call"]: row for row in self.ledger() if row["event"] == "end"}

    def test_two_workers_run_at_once_and_a_third_is_refused(self) -> None:
        self.start()
        self.assertEqual(self.call_tool(0, model="m"), {})
        self.assertEqual(self.call_tool(1, model="m"), {})
        out = self.hook(dict(pre_tool(SESSION, "Agent", dict(WORKER, prompt="third")), tool_use_id=TOOLS[2]))
        self.assertEqual(self.decision(out), "deny")
        self.assertEqual(self.reason(out), autorun.say("autorun.deny.busy_parallel", open=2, max=2))
        starts = [row for row in self.ledger() if row["event"] == "start"]
        self.assertEqual([(row["call"], row["tool_use_id"], row["step"]) for row in starts], [(1, TOOLS[0], 1), (2, TOOLS[1], 2)])
        self.assertEqual(sorted(self.run_state()["calls"]), sorted(TOOLS[:2]))

    def test_neither_the_main_stop_nor_the_background_return_frees_the_slot_the_workers_own_stop_does(self) -> None:
        self.start(1)
        self.assertEqual(self.call_tool(0, model="m"), {})
        self.background(0)  # "Agent started in background": the call returned, the worker did not end
        self.child_of(0)
        self.stop()  # the main chat's Stop comes before the worker's
        out = self.call_tool(1, model="m")
        self.assertEqual((self.decision(out), self.reason(out)), ("deny", autorun.say("autorun.deny.busy")))  # parallel 1: the text of the one-at-a-time rule
        self.assertEqual(self.run_state()["calls"][TOOLS[0]]["agent"], AGENTS[0])
        self.assertEqual(self.ends(), {})
        self.child_stop(0)
        self.assertEqual(self.run_state()["calls"], {})
        self.assertEqual(list(self.ends()), [1])
        self.assertEqual(self.call_tool(1, model="m"), {})

    def test_the_end_line_of_each_call_has_its_own_files_and_credits(self) -> None:
        self.start()
        home = Home(self, SESSION)
        self.env = dict(self.env, **{"COPILOT_HOME": str(home.folder)})  # the hook runs in its own process: it reads the same Copilot home
        home.add(priced(500.0))  # what the session spent before the run
        self.two_running(begun=True)
        home.add(worker_started(AGENTS[0], TOOLS[0]) + worker_started(AGENTS[1], TOOLS[1]))
        home.add(priced(4.5, AGENTS[0]) + priced(7.0, AGENTS[1]) + priced(1.25, AGENTS[0]) + priced(2.0))  # interleaved, as in the real file
        self.write("DEV/a.sql", session=AGENTS[0])
        self.write("DEV/b.sql", session=AGENTS[1])
        self.write("notes-a.md", session=AGENTS[0])
        for name, agent in (("DEV/a.sql", AGENTS[0]), ("DEV/b.sql", AGENTS[1]), ("notes-a.md", AGENTS[0])):
            data = post_tool(agent, "Write", {"path": f"{TASK}/{name}", "file_text": "x"})
            data["cwd"] = str(self.root)
            self.hook(data)
        (self.task / "DEV" / "term.md").write_text("by the terminal\n", encoding="utf-8")  # no write hook: with two workers nobody can say whose it is
        self.child_stop(1, "DONE: b")
        self.child_stop(0, "DONE: a")
        ends = self.ends()
        self.assertEqual(sorted(ends[1]["files"]), ["DEV/a.sql", "notes-a.md"])
        self.assertEqual(ends[2]["files"], ["DEV/b.sql"])
        self.assertAlmostEqual(ends[1]["credits"], 5.75)
        self.assertAlmostEqual(ends[2]["credits"], 7.0)
        self.assertEqual((ends[1]["agent_id"], ends[2]["agent_id"]), (AGENTS[0], AGENTS[1]))
        for row in ends.values():
            self.assertTrue(row["files_hook_only"])
            self.assertNotIn("approx", row)
            self.assertEqual(row["result"], "done")

    def test_the_gate_refusals_of_a_worker_are_counted_in_its_own_call(self) -> None:
        self.two_running()
        self.assertEqual(self.decision(self.write("TODO.md", session=AGENTS[1])), "deny")
        self.assertEqual(self.decision(self.write("../../../../.harness/policies/gate.json", session=AGENTS[1])), "deny")
        self.child_stop(0)
        self.child_stop(1)
        ends = self.ends()
        self.assertEqual((ends[1]["denied"], ends[1]["held"]), (0, 0))
        self.assertEqual(ends[2]["denied"], 2)
        self.assertEqual(autorun.questions_of(self.root, TASK)[0]["step"], 2)  # the held line names the step of the call that made it

    def test_a_file_of_another_open_worker_is_refused_and_free_when_that_worker_ends(self) -> None:
        self.two_running()
        self.assertEqual(self.write("DEV/shared.sql", session=AGENTS[0]), {})
        out = self.write("DEV/shared.sql", session=AGENTS[1])
        self.assertEqual(self.decision(out), "deny")
        self.assertEqual(self.reason(out), autorun.say("autorun.deny.claimed", shown="DEV/shared.sql", step=1, call=1))
        self.assertEqual(self.write("DEV/shared.sql", session=AGENTS[0]), {})  # its own file again
        self.assertEqual(self.write("DEV/other.sql", session=AGENTS[1]), {})
        self.child_stop(0)
        self.assertEqual(self.run_state()["claims"], {"dev/other.sql": 2})  # the claims of the ended call are released
        self.assertEqual(self.write("DEV/shared.sql", session=AGENTS[1]), {})

    def test_a_write_of_a_session_that_cannot_be_placed_is_refused_until_it_binds_by_prompt(self) -> None:
        self.start()
        self.assertEqual(self.call_tool(0, model="m"), {})  # two calls open, neither bound to a subagent
        self.assertEqual(self.call_tool(1, model="m"), {})
        third = "child-third"
        self.hook(payload("UserPromptSubmit", third, prompt="something that is no call message"))
        update_state(self.root, "vscode", third, lambda state: state.update(parent_session_id=SESSION, active_task=self.session_state(SESSION)["active_task"]))
        out = self.write("DEV/a.sql", session=third)
        self.assertEqual((self.decision(out), self.reason(out)), ("deny", autorun.say("autorun.deny.unbound", shown="DEV/a.sql")))
        self.hook(payload("UserPromptSubmit", third, prompt=self.PROMPTS[0]))  # its call message: now it is the subagent of call 1
        self.assertEqual(self.run_state()["calls"][TOOLS[0]]["agent"], third)
        self.assertEqual(self.write("DEV/a.sql", session=third), {})

    def test_the_refused_write_is_counted_in_the_tally_of_the_worker_that_was_refused(self) -> None:
        self.two_running()
        self.write("DEV/shared.sql", session=AGENTS[0])
        self.write("DEV/shared.sql", session=AGENTS[1])
        self.child_stop(0)
        self.child_stop(1)
        self.assertEqual((self.ends()[1]["denied"], self.ends()[2]["denied"]), (0, 1))

    def test_one_worker_at_a_time_makes_no_claims(self) -> None:
        self.start(1)
        self.assertEqual(self.call_tool(0, model="m"), {})
        self.child_of(0)
        self.assertEqual(self.write("DEV/a.sql", session=AGENTS[0]), {})
        self.assertEqual(self.run_state()["claims"], {})

    def test_with_one_worker_the_terminal_writes_are_still_found_and_nothing_is_marked_hook_only(self) -> None:
        self.start(1)
        self.assertEqual(self.call_tool(0, model="m"), {})
        (self.task / "DEV").mkdir(exist_ok=True)
        (self.task / "DEV" / "term.md").write_text("by the terminal\n", encoding="utf-8")
        self.end()
        end = self.ends()[1]
        self.assertEqual(end["files"], ["DEV/term.md"])
        self.assertNotIn("files_hook_only", end)

    def test_a_call_ends_once_whichever_end_comes_first(self) -> None:
        self.two_running()
        self.child_stop(0)
        self.hook(subagent_stop(SESSION, "worker", AGENTS[0], "DONE: a"))  # the main chat's SubagentStop for the same subagent, later
        self.assertEqual([row["call"] for row in self.ledger() if row["event"] == "end"], [1])
        self.assertEqual(list(self.run_state()["calls"]), [TOOLS[1]])  # the other call is not touched
        self.hook(subagent_stop(SESSION, "worker", AGENTS[1], "QUESTION: which? | took: none"))
        self.assertEqual(self.ends()[2]["result"], "parked")  # the SubagentStop carries the reply the child's Stop may not

    def test_a_child_stop_without_a_reply_says_so(self) -> None:
        self.two_running()
        self.hook(payload("Stop", AGENTS[0]))
        self.assertIs(self.ends()[1]["reply"], False)

    def test_a_synchronous_return_ends_the_call_by_its_tool_use_id(self) -> None:
        """VS Code: the call returns when the subagent is done, with its reply; with two calls open only the one whose id it is ends."""
        self.start()
        self.assertEqual(self.call_tool(0, model="m"), {})
        self.assertEqual(self.call_tool(1, model="m"), {})
        data = post_tool(SESSION, "Agent", dict(WORKER, prompt=self.PROMPTS[1]), "QUESTION: which? | took: none")
        data["tool_use_id"] = TOOLS[1]
        self.hook(data)
        self.assertEqual({call: row["result"] for call, row in self.ends().items()}, {2: "parked"})
        self.assertEqual(list(self.run_state()["calls"]), [TOOLS[0]])
        failed = payload("PostToolUseFailure", SESSION, tool_name="Agent", tool_input=dict(WORKER, prompt=self.PROMPTS[0]), error="failed to start")
        failed["tool_use_id"] = TOOLS[0]
        self.hook(failed)
        self.assertEqual(self.ends()[1]["result"], "failed")

    def test_a_legacy_worker_open_still_holds_the_slot_and_ends_with_the_worker(self) -> None:
        self.start(1)
        self.assertEqual(self.call_tool(0, model="m"), {})
        self.change(worker_open={"call": 1, "at": autorun.utc_now()}, calls={})
        self.assertEqual(self.decision(self.call_tool(1, model="m")), "deny")
        self.assertNotIn("worker_open", self.run_state())
        self.end()
        self.assertEqual(self.run_state()["calls"], {})
        self.assertEqual(self.call_tool(1, model="m"), {})

    def test_the_card_and_the_agents_list_every_running_worker(self) -> None:
        from modules.task import autorun_board, taskagents

        self.two_running()
        card = autorun_board.card(self.root, TASK)
        self.assertEqual((card["parallel"], [(row["n"], row["call"]) for row in card["running"]]), (2, [(1, 1), (2, 2)]))
        self.assertEqual(card["current"]["n"], 1)
        found = taskagents.autorun_of(self.root, TASK, self.data())
        self.assertEqual((found["parallel"], found["running"]), (2, [1, 2]))
        self.child_stop(0)
        self.assertEqual([row["n"] for row in autorun_board.card(self.root, TASK)["running"]], [2])


SCOPED = (
    "# TODO\n\n- [ ] 改 a.sql (files: DEV/a.sql, DEV/shared.sql)\n- [ ] 写测试说明 (model: m) (files: DEV/b.sql, DEV/shared.sql)\n- [ ] 第三步 (files: DEV/c.sql)\n"
)


class WorkersWithoutAutorunTests(HookCase):
    """The workers switch alone (autorun off, parallel-subagents goal): worker calls are let through by the switch, handed out by the files of each step, and written to the run ledger."""

    PROMPTS = ("改 a.sql: 照 PLAN 的第 1 节做", "写测试说明: 照 PLAN 的第 2 节做", "第三步: 做")
    call_tool = ParallelWorkerTests.call_tool
    background = ParallelWorkerTests.background
    child_of = ParallelWorkerTests.child_of
    child_stop = ParallelWorkerTests.child_stop
    ends = ParallelWorkerTests.ends

    def start(self, workers: int = 2, todo: str = SCOPED) -> None:
        self.prepare(todo=todo)
        subagents.set_by_person(self.root, NAME, workers=workers, interactive=True)

    def running(self, numbers: Any = (0, 1)) -> None:
        for number in numbers:
            self.assertEqual(self.call_tool(number), {})
            self.background(number)
            self.child_of(number)

    def test_workers_two_lets_two_calls_through_with_autorun_off_and_refuses_a_third(self) -> None:
        self.start(todo="# TODO\n\n- [ ] 改 a.sql\n- [ ] 写测试说明\n- [ ] 第三步\n")
        self.assertFalse(autorun.is_on(self.data()))
        self.assertEqual(self.call_tool(0), {})
        self.assertEqual(self.call_tool(1), {})
        out = self.call_tool(2)
        self.assertEqual((self.decision(out), self.reason(out)), ("deny", autorun.say("autorun.deny.busy_parallel", open=2, max=2)))
        starts = [row for row in self.ledger() if row["event"] == "start"]
        self.assertEqual([(row["call"], row["tool_use_id"], row["step"]) for row in starts], [(1, TOOLS[0], 1), (2, TOOLS[1], 2)])
        self.assertEqual(sorted(self.run_state()["calls"]), sorted(TOOLS[:2]))
        self.assertNotIn("state", self.run_state())  # a run was not begun: only the calls are kept
        self.background(0)
        self.child_of(0)
        self.child_stop(0)
        self.assertEqual(self.call_tool(2), {})  # the end of one worker lets the next in

    def test_workers_one_without_autorun_is_refused_and_says_how_to_switch_it_on(self) -> None:
        self.start(workers=1)
        out = self.call_tool(0)
        self.assertEqual((self.decision(out), self.reason(out)), ("deny", autorun.say("subagents.deny.off")))
        self.assertIn("task subagents set --workers 2", self.reason(out))
        self.assertEqual(self.ledger(), [])
        self.assertNotIn("calls", self.data().get("autorun") or {})

    def test_a_step_whose_files_overlap_a_running_step_is_refused_and_nothing_is_registered(self) -> None:
        self.start()
        self.assertEqual(self.call_tool(0), {})
        out = self.call_tool(1)  # step 2 lists DEV/shared.sql, which step 1 holds
        self.assertEqual(self.decision(out), "deny")
        self.assertEqual(self.reason(out), autorun.say("subagents.deny.overlap", step=1, shown="DEV/shared.sql", text="改 a.sql"))
        self.assertIn("1", self.reason(out))
        self.assertEqual([row["call"] for row in self.ledger() if row["event"] == "start"], [1])
        run = self.run_state()
        self.assertEqual((list(run["calls"]), run["worker_calls"]), ([TOOLS[0]], 1))
        self.assertEqual(run["claims"], {"dev/a.sql": 1, "dev/shared.sql": 1})
        self.background(0)
        self.child_of(0)
        self.child_stop(0)
        self.assertEqual(self.run_state()["claims"], {})  # the files are free when the call ends
        self.assertEqual(self.call_tool(1), {})

    def test_a_step_with_free_files_runs_beside_another_and_a_step_without_files_is_not_held_back(self) -> None:
        self.start(todo="# TODO\n\n- [ ] 改 a.sql (files: DEV/a.sql)\n- [ ] 写测试说明 (files: DEV/b.sql)\n- [ ] 第三步\n")
        self.assertEqual(self.call_tool(0), {})
        self.assertEqual(self.call_tool(1), {})
        self.assertEqual(self.run_state()["claims"], {"dev/a.sql": 1, "dev/b.sql": 2})
        self.background(0)
        self.child_of(0)
        self.child_stop(0)
        self.assertEqual(self.call_tool(2), {})  # no files written: nothing to overlap

    def test_a_write_outside_the_scope_is_let_through_when_free_and_refused_when_held(self) -> None:
        self.start(todo="# TODO\n\n- [ ] 改 a.sql (files: DEV/a.sql)\n- [ ] 写测试说明 (files: DEV/b.sql)\n")
        self.running()
        self.assertEqual(self.write("DEV/a.sql", session=AGENTS[0]), {})  # its own scope
        out = self.write("DEV/b.sql", session=AGENTS[0])  # the scope of step 2
        self.assertEqual((self.decision(out), self.reason(out)), ("deny", autorun.say("autorun.deny.claimed", shown="DEV/b.sql", step=2, call=2)))
        self.assertEqual(self.write("DEV/free.sql", session=AGENTS[0]), {})  # in nobody's scope: let through, and held
        self.assertEqual(self.run_state()["claims"]["dev/free.sql"], 1)
        out = self.write("DEV/free.sql", session=AGENTS[1])
        self.assertEqual((self.decision(out), self.reason(out)), ("deny", autorun.say("autorun.deny.claimed", shown="DEV/free.sql", step=1, call=1)))
        self.assertEqual(self.write("DEV/b.sql", session=AGENTS[1]), {})
        self.child_stop(0)
        self.child_stop(1)
        self.assertEqual((self.ends()[1]["denied"], self.ends()[2]["denied"]), (1, 1))

    def test_a_write_of_a_session_that_is_no_worker_passes_when_no_call_is_open(self) -> None:
        self.start()
        self.child()  # a subagent session (a reviewer, say) while no worker is called
        self.assertEqual(self.write("DEV/a.sql", session=CHILD), {})

    def test_the_ledger_has_start_and_end_rows_with_files_summary_and_credits_without_autorun(self) -> None:
        self.start(todo="# TODO\n\n- [ ] 改 a.sql (files: DEV/a.sql)\n- [ ] 写测试说明 (files: DEV/b.sql)\n")
        home = Home(self, SESSION)
        self.env = dict(self.env, **{"COPILOT_HOME": str(home.folder)})
        home.add(priced(500.0))
        self.running()
        home.add(worker_started(AGENTS[0], TOOLS[0]) + worker_started(AGENTS[1], TOOLS[1]))
        home.add(priced(4.5, AGENTS[0]) + priced(7.0, AGENTS[1]) + priced(1.25, AGENTS[0]))
        for name, agent in (("DEV/a.sql", AGENTS[0]), ("DEV/b.sql", AGENTS[1])):
            self.write(name, session=agent)
            data = post_tool(agent, "Write", {"path": f"{TASK}/{name}", "file_text": "x"})
            data["cwd"] = str(self.root)
            self.hook(data)
        self.child_stop(1, "wrote b\nDONE: wrote DEV/b.sql, 3 lines")
        self.hook(subagent_stop(SESSION, "worker", AGENTS[0], "x" * 400 + "\nDONE: " + "y" * 400))
        ends = self.ends()
        self.assertEqual([row["event"] for row in self.ledger()], ["start", "start", "end", "end"])
        self.assertEqual((ends[1]["files"], ends[2]["files"]), (["DEV/a.sql"], ["DEV/b.sql"]))
        self.assertEqual(ends[2]["summary"], "DONE: wrote DEV/b.sql, 3 lines"[len("DONE: "):])
        self.assertEqual((len(ends[1]["summary"]), set(ends[1]["summary"])), (300, {"y"}))
        self.assertAlmostEqual(ends[1]["credits"], 5.75)
        self.assertAlmostEqual(ends[2]["credits"], 7.0)
        self.assertEqual((ends[1]["result"], ends[2]["result"]), ("done", "done"))
        self.assertEqual(self.run_state()["calls"], {})

    def test_a_worker_session_never_writes_the_four_files_even_with_autorun_off(self) -> None:
        self.start(todo="# TODO\n\n- [ ] 改 a.sql (files: DEV/a.sql)\n- [ ] 写测试说明 (files: DEV/b.sql)\n")
        self.running()
        for name in ("TODO.md", "TASK.md", "LOG.md", "QUESTIONS.md"):
            out = self.write(name, session=AGENTS[0])
            self.assertEqual(self.decision(out), "deny", name)
            self.assertEqual(self.reason(out), autorun.say("autorun.deny.write_worker", shown=f"{TASK}/{name}"))
        self.assertEqual(self.write("DEV/a.sql", session=AGENTS[0]), {})  # its own files are fine
        self.assertEqual(self.write("TODO.md"), {})  # the default agent keeps them
        self.child_stop(0)
        self.assertEqual(self.ends()[1]["denied"], 4)

    def test_a_reviewer_session_is_not_bound_to_a_worker_call_nor_claim_checked(self) -> None:
        import time as clock

        self.start(todo="# TODO\n\n- [ ] 改 a.sql (files: DEV/a.sql)\n- [ ] 写测试说明 (files: DEV/b.sql)\n")
        self.assertEqual(self.call_tool(0), {})  # one worker call open, no subagent bound to it yet
        reviewer = "child-reviewer"
        update_state(self.root, "vscode", SESSION, lambda state: state["subagents"]["active"].append(
            {"agent_id": "reviewer@1", "agent_type": "reviewer", "at": clock.time(), "awaiting_child": False, "child_session_id": reviewer}))
        self.hook(payload("UserPromptSubmit", reviewer, prompt="check the result"))
        update_state(self.root, "vscode", reviewer, lambda state: state.update(parent_session_id=SESSION, active_task=self.session_state(SESSION)["active_task"]))
        self.assertEqual(self.write("review-notes.md", session=reviewer), {})
        self.assertEqual(self.write("DEV/a.sql", session=reviewer), {})  # a file the worker's step holds: not checked, the reviewer is no worker
        data = post_tool(reviewer, "Write", {"path": f"{TASK}/review-notes.md", "file_text": "x"})
        data["cwd"] = str(self.root)
        self.hook(data)
        call = self.run_state()["calls"][TOOLS[0]]
        self.assertEqual((call["agent"], call["bound_by"]), ("", ""))
        self.assertEqual(self.run_state()["claims"], {"dev/a.sql": 1})
        from core.autorunfiles import tally_of

        self.assertEqual(tally_of(self.root, TASK, 1).get("files", []), [])
        self.assertEqual(self.write("TODO.md", session=reviewer), {})  # not a worker: the four files are not its to be kept from

    def test_a_session_of_unknown_type_is_not_bound_by_order(self) -> None:
        self.start()
        self.assertEqual(self.call_tool(0), {})
        self.child()  # no record of what the child is
        out = self.write("DEV/a.sql", session=CHILD)
        self.assertEqual((self.decision(out), self.reason(out)), ("deny", autorun.say("autorun.deny.unbound", shown="DEV/a.sql")))
        self.assertEqual(self.run_state()["calls"][TOOLS[0]]["agent"], "")

    def test_a_task_that_only_stored_a_worker_call_is_not_in_autorun_for_the_reminders(self) -> None:
        from core.context import Context
        from modules.task import handler

        self.start()
        self.assertEqual(self.call_tool(0), {})
        self.end()
        data = self.data()
        self.assertTrue(data["autorun"] and not autorun.is_on(data))  # a call was stored, autorun never was on
        self.assertFalse(handler.autorun_running(data))
        ctx = Context(self.root, {"modules": {}})
        data = dict(data, promote={"state": "done"})
        self.assertIsNotNone(handler.write_back_stop(ctx, data))  # the steps are not ticked: the reminder fires as on main
        self.assertIsNone(handler.write_back_stop(Context(self.root, {"modules": {}}), dict(data, autorun=dict(data["autorun"], state="on"))))

    SYNC = json.loads((Path(__file__).parent / "data" / "sync_workers_s1.json").read_text(encoding="utf-8"))  # a real run: two workers in one reply, mode sync

    def sync_run(self, with_events: bool = True) -> List[Dict[str, Any]]:
        """Two worker calls in one reply as Copilot CLI sent them (`mode: sync`, the same first 200 characters, the result is not a "started in background" text); each child's first prompt is its call's whole message."""
        calls = self.SYNC["calls"]
        files = ("notes/orders-summary.md", "notes/customer-summary.md")
        todo = "# TODO\n\n" + "".join(f"- [ ] {call['step']} (files: {name})\n" for call, name in zip(calls, files))
        self.start(todo=todo)
        home = Home(self, SESSION)
        self.env = dict(self.env, **{"COPILOT_HOME": str(home.folder)})
        self.assertEqual(calls[0]["prompt"][:200], calls[1]["prompt"][:200])
        for call in calls:
            data = pre_tool(SESSION, "Agent", {"agent_type": "worker", "mode": "sync", "name": "w", "prompt": call["prompt"]})
            data["tool_use_id"] = call["tool"]
            self.assertEqual(self.hook(data), {})
        if with_events:
            home.add("".join(json.dumps(call["started"]) + "\n" for call in calls))
        for call in calls:  # the child's state is linked to its parent before its first prompt, as the engine does for a claimed child
            update_state(self.root, "vscode", call["agent"], lambda state: state.update(parent_session_id=SESSION, active_task=self.session_state(SESSION)["active_task"]))
            self.hook(payload("UserPromptSubmit", call["agent"], prompt=call["prompt"]))
        return calls

    def finish_sync(self, calls: List[Dict[str, Any]], files: Any) -> None:
        for call, name in zip(calls, files):
            self.assertEqual(self.write(name, session=call["agent"]), {})  # the write of the child that is bound passes
            data = post_tool(call["agent"], "Write", {"path": f"{TASK}/{name}", "file_text": "x"})
            data["cwd"] = str(self.root)
            self.hook(data)
        for call in calls:
            self.hook(payload("Stop", call["agent"]))  # the subagent's own Stop comes first and carries no reply
        for call in calls:  # the reply of mode sync: the main chat's PostToolUse of the Agent call
            data = post_tool(SESSION, "Agent", {"agent_type": "worker", "mode": "sync", "prompt": call["prompt"]}, call["reply"])
            data["tool_use_id"] = call["tool"]
            self.hook(data)

    def check_sync(self, calls: List[Dict[str, Any]], files: Any, how: str) -> None:
        from modules.task import subagents as sub

        shown = sub.view(self.root, TASK)["calls"]
        self.assertEqual([row["files"] for row in shown], [[name] for name in files])  # each call has its own file
        for call, row in zip(calls, shown):
            self.assertEqual(row["result"], "done")
            self.assertEqual(row["summary"], autorun.summary_of(call["reply"]))
            self.assertTrue(row["summary"].startswith("Wrote"))
        self.assertEqual(len([row for row in self.ledger() if row["event"] == "end"]), 2)  # no call ended twice
        self.assertEqual(len([row for row in self.ledger() if row["event"] == "reply"]), 2)
        self.assertEqual(self.run_state()["calls"], {})

    def test_sync_calls_with_the_same_first_200_characters_are_bound_by_the_events_pair(self) -> None:
        calls = self.sync_run()
        bound = {key: (call["agent"], call["bound_by"]) for key, call in self.run_state()["calls"].items()}
        self.assertEqual(bound, {call["tool"]: (call["agent"], "events") for call in calls})
        files = ("notes/orders-summary.md", "notes/customer-summary.md")
        self.finish_sync(calls, files)
        self.check_sync(calls, files, "events")
        self.assertFalse([row for row in self.ends().values() if row["denied"]])

    def test_sync_calls_without_an_events_row_are_bound_by_the_whole_prompt(self) -> None:
        calls = self.sync_run(with_events=False)
        bound = {key: (call["agent"], call["bound_by"]) for key, call in self.run_state()["calls"].items()}
        self.assertEqual(bound, {call["tool"]: (call["agent"], "prompt") for call in calls})
        files = ("notes/orders-summary.md", "notes/customer-summary.md")
        self.finish_sync(calls, files)
        self.check_sync(calls, files, "prompt")

    def test_a_child_whose_prompt_matches_only_by_its_first_words_is_not_bound_when_two_calls_share_them(self) -> None:
        calls = self.sync_run(with_events=False)
        other = "child-other"
        update_state(self.root, "vscode", other, lambda state: state.update(parent_session_id=SESSION, active_task=self.session_state(SESSION)["active_task"]))
        # (both calls are bound already by the loop above; a third child with the same first words finds no free call)
        self.hook(payload("UserPromptSubmit", other, prompt=calls[0]["prompt"][:400] + " changed"))
        self.assertEqual(sorted(call["agent"] for call in self.run_state()["calls"].values()), sorted(call["agent"] for call in calls))

    def test_an_end_without_a_done_line_has_an_empty_summary(self) -> None:
        self.start()
        self.assertEqual(self.call_tool(0), {})
        self.end("did it")
        self.assertEqual(self.ends()[1]["summary"], "")

    def test_the_row_and_the_view_list_the_open_calls_with_their_files_and_summaries(self) -> None:
        from modules.task import subagents as sub, taskagents

        self.start(todo="# TODO\n\n- [ ] 改 a.sql (files: DEV/a.sql)\n- [ ] 写测试说明 (files: DEV/b.sql)\n")
        self.running()
        rows = taskagents.workers_of(self.data())
        self.assertEqual([(row["call"], row["step"], row["text"], row["files"], row["model"]) for row in rows], [(1, 1, "改 a.sql", ["DEV/a.sql"], ""), (2, 2, "写测试说明", ["DEV/b.sql"], "")])
        self.assertTrue(all(row["since"] for row in rows))
        self.assertEqual([row["call"] for row in taskagents.of(self.root, TASK, self.data())["workers"]], [1, 2])
        self.child_stop(0, "DONE: made a")
        shown = sub.view(self.root, TASK)
        self.assertEqual([(step["n"], step["files"], step["running_call"]) for step in shown["steps"]], [(1, ["DEV/a.sql"], None), (2, ["DEV/b.sql"], 2)])
        self.assertEqual([(row["call"], row["result"], row["summary"]) for row in shown["calls"]], [(1, "done", "made a"), (2, "running", "")])
        self.assertEqual([row["call"] for row in taskagents.workers_of(self.data())], [2])


class SubagentStartTests(HookCase):
    def test_the_worker_gets_its_task_and_rule(self) -> None:
        self.prepare()
        self.on()
        text = self.hook(subagent_start(SESSION, "worker")).get("additionalContext", "")
        self.assertIn(TASK, text)
        self.assertIn("QUESTION:", text)
        self.assertIn("Language", text.replace("语言", "Language")) if "Language" in text else self.assertIn("语言", text)

    def test_nothing_without_autorun(self) -> None:
        self.prepare()
        self.assertEqual(self.hook(subagent_start(SESSION, "worker")), {})

    def test_the_worker_is_told_the_skills_kept_for_its_kind_of_task(self) -> None:
        from core import kindskills, tasks

        folder = self.root / kindskills.SKILLS_DIR / "generic-kept-sample"
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text("---\nname: generic-kept-sample\ndescription: 'A sample. Use when a step asks for it.'\ntask-kind: " + ", ".join(tasks.KINDS) + "\n---\n", encoding="utf-8")
        self.prepare()
        off = self.hook(subagent_start(SESSION, "worker")).get("additionalContext", "")  # workers switched on by the person, no autorun: the names only
        self.assertIn("generic-kept-sample", off)
        self.assertIn(kindskills.SKILLS_DIR, off)
        self.assertNotIn("QUESTION:", off)
        self.on()
        text = self.hook(subagent_start(SESSION, "worker")).get("additionalContext", "")
        self.assertIn("generic-kept-sample", text)
        self.assertIn("QUESTION:", text)

    def test_the_worker_is_told_the_names_of_the_domain_skills_of_its_task(self) -> None:
        from modules.task import tasklife

        folder = self.root / "knowledge-base" / "domains" / "sales" / "skills" / "domain-sales-load-check"
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text("---\nname: domain-sales-load-check\ndescription: 'Check a sales load job. Use when a sales load fails.'\ntype: unit\nspecificTo: sales\n---\n", encoding="utf-8")
        self.prepare()
        tasklife.set_domains(self.root, TASK, ["sales"])
        text = self.hook(subagent_start(SESSION, "worker")).get("additionalContext", "")
        self.assertIn("domain-sales-load-check", text)
        self.assertIn("knowledge-base/domains/sales/skills/domain-sales-load-check/SKILL.md", text)
        self.assertIn("Check a sales load job", text)  # a worker is a chat of its own: what each skill is for, as a first turn tells it


class StopHookTests(HookCase):
    def test_stop_hook_active_reaches_the_count_and_the_ninth_stop_does_not_block(self) -> None:
        self.prepare()
        self.on()
        self.change(max_stalls=100)
        self.assertEqual(self.stop(stop_hook_active=False).get("decision"), "block")
        for _ in range(7):
            self.assertEqual(self.stop(stop_hook_active=True).get("decision"), "block")
        self.assertEqual(self.run_state()["in_row"], 8)
        ninth = self.stop(stop_hook_active=True)
        self.assertNotEqual(ninth.get("decision"), "block", ninth)
        run = self.run_state()
        self.assertEqual(run["state"], "on")
        self.assertTrue(run["relay_wanted"])
        self.assertIsNone(run["stopped"])
        self.assertEqual(self.stop(stop_hook_active=False).get("decision"), "block")  # not the answer to a block: the count starts again
        self.assertEqual(self.run_state()["in_row"], 1)

    def test_a_pit_lets_the_stop_through_and_the_run_stays_on(self) -> None:
        self.prepare()
        self.on()
        self.change(pit={"why": "compact", "at": "2026-01-01T00:00:00+00:00"})
        self.assertNotEqual(self.stop().get("decision"), "block")
        self.assertEqual(self.run_state()["state"], "on")


class AskTests(HookCase):
    def ask(self, session: str = SESSION, name: str = "ask_user") -> Dict[str, Any]:
        return self.hook(pre_tool(session, name, ASK))

    def test_refused_while_a_step_is_open_by_either_name_and_counted_nowhere(self) -> None:
        self.prepare()
        self.on()
        before = self.run_state()
        for name in ("ask_user", "AskUserQuestion"):
            out = self.ask(name=name)
            self.assertEqual(self.decision(out), "deny", name)
            self.assertIn("QUESTIONS.md", self.reason(out))
        after = self.data()
        self.assertEqual({key: after["autorun"][key] for key in ("steps", "stalls", "in_row", "worker_calls", "calls_since_tick", "stopped", "state")}, {key: before[key] for key in ("steps", "stalls", "in_row", "worker_calls", "calls_since_tick", "stopped", "state")})
        self.assertIsNone(after["waiting"])  # the board is not told "asking"
        row = [item for item in self.session_log(SESSION) if item.get("tool_name") == "ask_user"][-1]
        self.assertEqual(row["kind"], "autorun-ask")

    def test_let_through_when_no_step_is_open(self) -> None:
        self.prepare()
        self.on()
        self.tick(2)
        self.assertEqual(self.ask(), {})

    def test_a_parked_step_is_not_open(self) -> None:
        self.prepare()
        self.on()
        (self.task / "TODO.md").write_text("# TODO\n\n- [?] 改 a.sql\n- [x] 写测试说明\n", encoding="utf-8")
        self.assertEqual(self.ask(), {})

    def test_the_worker_never_asks(self) -> None:
        self.prepare()
        self.on()
        self.tick(2)
        self.child()
        out = self.ask(CHILD)
        self.assertEqual(self.decision(out), "deny")
        self.assertIn("QUESTION:", self.reason(out))

    def test_a_task_not_in_autorun_is_not_touched(self) -> None:
        self.prepare()
        self.assertEqual(self.ask(), {})

    def test_a_run_has_no_time_to_move_and_the_ask_leaves_no_mark(self) -> None:
        """No time limit: the question tool keeps no `ask_since` mark and the answer of a person moves nothing in the run."""
        self.prepare()
        self.on()
        self.tick(2)
        self.assertEqual(self.ask(), {})
        self.assertNotIn("ask_since", self.module_state(SESSION))
        before = self.run_state()
        self.hook(post_tool(SESSION, "ask_user", ASK, "a"))
        self.assertEqual(self.run_state(), before)
        self.assertNotIn("until", self.run_state())

    def test_a_return_without_autorun_writes_nothing(self) -> None:
        self.prepare()
        before = self.data()["updated_at"]
        self.hook(post_tool(SESSION, "ask_user", ASK, "a"))
        self.assertEqual(self.data()["updated_at"], before)


class WriteLimitTests(HookCase):
    def test_the_default_agent_writes_only_four_files_in_autorun(self) -> None:
        self.prepare()
        self.on()
        for name in ("TODO.md", "TASK.md", "LOG.md", "QUESTIONS.md"):
            self.assertEqual(self.write(name), {}, name)
        for name in ("DEV/a.sql", "notes.md", "work/x.md", "TEST.md"):  # TEST.md is the worker's: the self-test step of TODO.md writes it
            out = self.write(name)
            self.assertEqual(self.decision(out), "deny", name)
            self.assertIn("worker", self.reason(out))

    def test_nobody_writes_plan_md_in_autorun_and_the_text_says_to_ask(self) -> None:
        self.prepare()
        self.on()
        self.child()
        for session in (SESSION, CHILD):  # the default agent and the worker
            out = self.write("PLAN.md", session=session)
            self.assertEqual(self.decision(out), "deny", session)
            self.assertEqual(self.reason(out), autorun.say("autorun.deny.plan", task=TASK, shown=f"{TASK}/PLAN.md"))
            self.assertIn("QUESTIONS.md", self.reason(out))
        self.assertEqual(self.write("QUESTIONS.md"), {}, "the question goes here")
        self.assertEqual(self.write("TODO.md"), {}, "and the steps it touches are parked here")
        self.assertEqual(self.run_state()["state"], "on", "a refused plan write stops nothing")
        self.assertEqual(self.run_state()["calls"], {})
        from core.autorunfiles import questions_of

        self.assertEqual(questions_of(self.root, TASK), [], "the refusal is not parked as a held call: the agent writes its own question")

    def test_the_worker_writes_what_the_gate_allows_except_the_four(self) -> None:
        self.prepare()
        self.on()
        self.child()
        for name in ("DEV/a.sql", "notes.md", "TEST.md"):
            self.assertEqual(self.write(name, session=CHILD), {}, name)
        for name in ("TODO.md", "TASK.md", "LOG.md", "QUESTIONS.md"):
            out = self.write(name, session=CHILD)
            self.assertEqual(self.decision(out), "deny", name)
            self.assertIn(name, self.reason(out))
        self.assertEqual(self.decision(self.write("REQ/x.md", session=CHILD)), "deny")  # the person's folder stays the person's

    def test_the_worker_still_needs_the_approved_plan_for_dev(self) -> None:
        self.prepare()
        self.on()
        self.child()
        self.write_plan("# 另一份计划\n")
        self.assertEqual(self.decision(self.write("DEV/a.sql", session=CHILD)), "deny")

    def test_without_autorun_nothing_changes(self) -> None:
        self.prepare()
        for name in ("DEV/a.sql", "PLAN.md", "notes.md", "TODO.md"):
            self.assertEqual(self.write(name), {}, name)

    def test_workers_without_autorun_may_still_write_plan_md_as_before(self) -> None:
        """Only a run refuses the plan: a worker of the workers switch (no autorun) is limited in the four files alone."""
        self.prepare()
        self.child()
        self.assertEqual(self.write("PLAN.md", session=CHILD), {})


class HeldCallTests(HookCase):
    def questions(self) -> List[Dict[str, Any]]:
        return autorun.questions_of(self.root, TASK)

    def test_a_refused_call_of_the_worker_is_a_held_line_with_the_next_number(self) -> None:
        self.prepare()
        self.on()
        self.call()
        self.child()
        self.assertEqual(self.decision(self.write("../../../../.harness/policies/gate.json", session=CHILD)), "deny")
        self.assertEqual(self.decision(self.write("../../../../.harness/policies/task.json", session=CHILD)), "deny")
        found = self.questions()
        self.assertEqual([(item["id"], item["step"], item["held"], item["took"], item["open"]) for item in found], [("H1", 1, True, "held", True), ("H2", 1, True, "held", True)])
        self.assertTrue(found[0]["text"].startswith("[held: Write]"))
        self.assertIn("gate.json", found[0]["text"])
        self.assertTrue((self.task / "QUESTIONS.md").read_text(encoding="utf-8").startswith("# Open questions\n"))

    def test_the_same_call_twice_in_a_row_is_one_line(self) -> None:
        self.prepare()
        self.on()
        self.child()
        for _ in range(2):
            self.write("../../../../.harness/policies/gate.json", session=CHILD)
        self.assertEqual(len(self.questions()), 1)
        self.assertEqual(self.questions()[0]["step"], 1)  # no call is running: the first open step

    def test_the_default_agent_and_the_write_limits_make_no_line(self) -> None:
        self.prepare()
        self.on()
        self.write("../../../../.harness/policies/gate.json")
        self.write("DEV/a.sql")
        self.child()
        self.write("TODO.md", session=CHILD)
        self.assertEqual(self.questions(), [])

    def test_a_workers_command_only_the_person_could_approve_parks_its_step_with_the_reason(self) -> None:  # autorun fence
        self.prepare()
        self.on()
        self.call()
        self.child()
        data = pre_tool(CHILD, "run_in_terminal", {"command": "rm -r build", "explanation": "t", "isBackground": False})
        data["cwd"] = str(self.root)  # not a target repository: most writes there are refused, never held
        out = self.hook(data)
        self.assertEqual(self.decision(out), "deny")
        self.assertIn("REFUSED: rm -r build", self.reason(out))
        (item,) = self.questions()
        self.assertEqual((item["step"], item["held"], item["took"]), (1, True, "held"))
        self.assertTrue(item["why"], "the gate's reason is kept for the closing list")
        self.assertFalse(autorun.steps_of(self.root, TASK)[0]["parked"], "the worker is still at work: it may find another way")
        self.assertEqual(autorun.blocked_of(self.root, TASK), [])
        self.end("REFUSED: rm -r build | " + item["why"])
        self.assertTrue(autorun.steps_of(self.root, TASK)[0]["parked"], "the call ended with no DONE: the step waits for the person")
        self.assertEqual(self.ledger()[-1]["result"], "parked")
        self.assertEqual(autorun.blocked_of(self.root, TASK), [{"id": "H1", "step": 1, "tool": "run_in_terminal", "command": "rm -r build", "why": item["why"], "whole": True}])
        self.assertEqual(autorun.status(self.root, TASK)["questions_open"], 0, "a held line is no question for the person")

    def refused_once(self) -> None:
        self.prepare()
        self.on()
        self.call()
        self.child()
        data = pre_tool(CHILD, "run_in_terminal", {"command": "rm -r build", "explanation": "t", "isBackground": False})
        data["cwd"] = str(self.root)  # not a target repository: most writes there are refused, never held
        self.assertEqual(self.decision(self.hook(data)), "deny")

    def test_a_refused_worker_that_finds_another_way_leaves_its_step_open(self) -> None:  # autorun fence, round 2
        self.refused_once()
        self.end("DONE: 改了 DEV/a.sql，没有删除 | files: DEV/a.sql | check: none")
        self.assertFalse(autorun.steps_of(self.root, TASK)[0]["parked"], "done another way: the agent checks and ticks it")
        self.assertEqual(autorun.blocked_of(self.root, TASK), [])

    def test_an_end_with_no_reply_parks_and_a_late_done_opens_the_step_again(self) -> None:  # autorun fence, round 2: Copilot CLI ends the call at the worker's own Stop, the reply comes later
        self.refused_once()
        number = self.ledger()[-1]["call"]
        autorun.write_end(self.root, TASK, {"n": number, "agent": "a-1"}, message="", reply=False)
        self.assertTrue(autorun.steps_of(self.root, TASK)[0]["parked"], "no reply yet: parked")
        autorun.late_reply(self.root, TASK, "DONE: 改了 DEV/a.sql | files: DEV/a.sql | check: none", agent="a-1")
        self.assertFalse(autorun.steps_of(self.root, TASK)[0]["parked"], "the reply says DONE: open again, for the agent to check and tick")

    def test_a_late_refused_reply_keeps_the_step_parked(self) -> None:
        self.refused_once()
        number = self.ledger()[-1]["call"]
        autorun.write_end(self.root, TASK, {"n": number, "agent": "a-1"}, message="", reply=False)
        autorun.late_reply(self.root, TASK, "REFUSED: rm -r build | 删除", agent="a-1")
        self.assertTrue(autorun.steps_of(self.root, TASK)[0]["parked"])

    def held_lines(self) -> List[tuple]:
        return [(item["id"], item["open"], item["answer"]) for item in self.questions() if item["held"]]

    def test_a_done_worker_ticks_the_held_lines_of_its_step_of_this_run_and_no_other(self) -> None:
        self.refused_once()
        autorun.park_held_call(self.root, TASK, "bash", "rm -r other")  # a line of step 1 ...
        with (self.task / "QUESTIONS.md").open("a", encoding="utf-8") as handle:
            handle.write("- [ ] H9 (step 1) [held: bash] by hand | took: held\n")  # ... one no call of the run wrote
        self.end("DONE: another way | files: DEV/a.sql | check: none")
        self.assertEqual(self.held_lines(), [("H1", False, "the worker went another way"), ("H2", False, "the worker went another way"), ("H9", True, "")])
        from modules.task import autorun_board

        card = autorun_board.card(self.root, TASK)
        self.assertEqual([(item["step"], item["command"]) for item in card["blocked_other"]], [(1, "rm -r build"), (1, "rm -r other")])

    def test_a_late_done_ticks_the_held_line_too(self) -> None:
        self.refused_once()
        number = self.ledger()[-1]["call"]
        autorun.write_end(self.root, TASK, {"n": number, "agent": "a-1"}, message="", reply=False)
        self.assertEqual(self.held_lines(), [("H1", True, "")])
        autorun.late_reply(self.root, TASK, "DONE: another way | files: DEV/a.sql | check: none", agent="a-1")
        self.assertEqual(self.held_lines(), [("H1", False, "the worker went another way")])

    def test_a_late_reply_that_still_names_a_refused_outside_call_leaves_the_step_parked(self) -> None:
        """Copilot CLI: the call ends first and the reply comes after it. `DONE:` alone opens the step again; beside a refusal of an outside call it does not."""
        for reply, parked in (("DONE: files\nREFUSED: x update 7 | needs approval", True), ("DONE: files", False)):
            self.refused_once()
            number = self.ledger()[-1]["call"]
            autorun.park_held_call(self.root, TASK, "bash", "x update 7", call=number)
            autorun.write_end(self.root, TASK, {"n": number, "agent": "a-1"}, message="", reply=False)
            autorun.late_reply(self.root, TASK, reply, agent="a-1")
            self.assertEqual((autorun.steps_of(self.root, TASK)[0]["parked"], bool(autorun.blocked_of(self.root, TASK))), (parked, parked), reply)
            self.setUp()

    def test_closing_the_task_ticks_the_open_held_lines_and_the_card_offers_nothing(self) -> None:
        self.refused_once()
        self.end("REFUSED: rm -r build | delete")
        from modules.task import autorun_board, task as task_ops

        self.assertTrue(autorun_board.card(self.root, TASK)["blocked"][0]["ask"])
        task_ops.close(self.root, NAME, "done with it", check_todo=False)
        self.assertEqual(self.held_lines(), [("H1", False, "task closed")])
        self.assertEqual(autorun_board.card(self.root, TASK)["blocked"], [])

    def test_the_command_is_kept_whole_and_a_cut_one_is_not_offered(self) -> None:
        self.prepare()
        self.on()
        long = "python3 - <<'X'\n" + "print('a b')\n" * 40 + "X"
        autorun.park_held_call(self.root, TASK, "bash", long, why="w", park=True)
        autorun.park_step(self.root, TASK, 1)
        (item,) = autorun.blocked_of(self.root, TASK)
        self.assertEqual((item["command"], item["whole"]), (long, True), "lines and length as they were")
        autorun.reopen_step(self.root, TASK, 1)
        autorun.park_held_call(self.root, TASK, "bash", "x " * 4000, why="w", park=True)
        autorun.park_step(self.root, TASK, 1)
        (item,) = autorun.blocked_of(self.root, TASK)
        self.assertEqual((len(item["command"]), item["whole"]), (4000, False))

    def test_a_run_that_ends_another_way_still_tells_the_agent_of_the_blocked_steps(self) -> None:
        self.refused_once()
        self.end("REFUSED: rm -r build | delete")
        told = autorun.turn_off(self.root, NAME, "going on would do harm")["next"]
        self.assertIn("rm -r build", told)
        self.assertIn("第 1 步", told)

    def test_the_credits_limit_tells_the_blocked_steps_once(self) -> None:
        self.refused_once()
        self.end("REFUSED: rm -r build | delete")
        self.assertIn("rm -r build", autorun.stop_at_limit(self.root, TASK))
        self.assertEqual(autorun.stop_at_limit(self.root, TASK), "", "the run is over already")

    def prompted(self, text: str = "what happened?") -> str:
        return self.context(self.prompt(text))

    def test_after_the_persons_stop_the_next_prompt_names_the_blocked_steps_once(self) -> None:
        self.refused_once()
        self.end("REFUSED: rm -r build | delete")
        autorun.turn_off(self.root, NAME, interactive=True)
        ask = messages.text("autorun.blocked.ask", n=1, tool="bash", command="rm -r build")
        self.assertNotIn(messages.text("autorun.blocked.later"), self.prompted(ask), "Do it in the chat: nothing stands against it")
        told = self.prompted()
        self.assertIn("rm -r build", told)
        self.assertNotIn(messages.text("autorun.blocked.stop"), told)
        self.assertNotIn("rm -r build", self.prompted())
        autorun.reopen_step(self.root, TASK, 1)
        self.on()
        self.assertNotIn("blocked_told", self.run_state(), "a new run")

    def test_a_run_ended_by_the_budget_at_a_stop_is_told_at_the_next_prompt_once(self) -> None:
        self.refused_once()
        self.end("REFUSED: rm -r build | delete")
        with mock.patch.object(subagents, "over", return_value=(100.0, 100)):
            autorun.on_stop(self.root, TASK)  # the Stop hook, in this process: the spend is patched
        self.assertEqual(self.run_state()["stopped"]["why"], "budget")
        self.assertIn("rm -r build", self.prompted())
        self.assertNotIn("rm -r build", self.prompted())

    def test_what_was_told_on_another_path_is_not_told_again(self) -> None:
        self.refused_once()
        self.end("REFUSED: rm -r build | delete")
        self.assertIn("rm -r build", autorun.stop_at_limit(self.root, TASK))
        self.assertNotIn("rm -r build", self.prompted())

    def test_a_run_left_with_only_blocked_steps_ends_blocked_and_a_real_question_is_asked_first(self) -> None:  # autorun fence
        self.prepare(review=False)
        self.on()
        (self.task / "TODO.md").write_text("# TODO\n\n- [x] 改 a.sql\n- [ ] 写测试说明\n", encoding="utf-8")
        autorun.park_held_call(self.root, TASK, "bash", "rm -r build", why="删除文件", park=True)
        autorun.park_step(self.root, TASK, 2)  # as the end of the refused worker call does
        autorun.append_question(self.root, TASK, 1, "哪个时区？", took="UTC")  # a real question of a done step: open until answered
        self.run_cli("task", "review", "self", "--verdict", "PASS", "--note", "ok")
        self.stop()
        self.assertEqual(self.run_state()["state"], "questions", "a question for the person is asked first")
        (asked,) = [item for item in self.questions() if not item["held"]]
        autorun.answer(self.root, NAME, [{"id": asked["id"], "text": "UTC"}], interactive=True)
        self.assertEqual(self.run_state()["state"], "on", "answered: the run goes on; the blocked step stays parked")
        self.assertTrue(autorun.steps_of(self.root, TASK)[1]["parked"])
        told = self.stop()
        self.assertEqual((self.run_state()["state"], self.run_state()["stopped"]["why"]), ("off", "blocked"))
        self.assertEqual(told.get("decision"), "block", "one last short turn: the agent tells the person what is left")
        text = json.dumps(told, ensure_ascii=False)
        self.assertIn("rm -r build", text)
        self.assertIn("第 2 步", text)
        after = self.stop()
        self.assertNotIn("blocked", json.dumps(after, ensure_ascii=False), after)
        from modules.task import autorun_board

        card = autorun_board.card(self.root, TASK)
        (held,) = card["blocked"]
        self.assertEqual((held["step"], held["command"], held["why"], held["whole"]), (2, "rm -r build", "删除文件", True))
        self.assertIn("rm -r build", held["ask"])
        self.assertTrue(all(not item["text"].startswith("[held:") for item in card["questions"]), "the Answers window never shows a held line")

    def test_an_answered_question_reopens_a_step_that_also_has_a_held_line_and_a_held_line_alone_keeps_it_parked(self) -> None:  # autorun fence, review round 1
        self.prepare(review=False)
        self.on()
        autorun.park_held_call(self.root, TASK, "bash", "rm -r build", why="删除文件", park=True)  # step 1
        autorun.park_step(self.root, TASK, 1)  # as the end of the refused worker call does
        self.assertEqual(autorun.reopen_answered(self.root, TASK), [], "a held line alone: the step stays blocked")
        autorun.append_question(self.root, TASK, 1, "用哪个目录？", took="none")
        (asked,) = [item for item in self.questions() if not item["held"]]
        autorun.answer(self.root, NAME, [{"id": asked["id"], "text": "DEV/out"}], interactive=True)
        self.assertFalse(autorun.steps_of(self.root, TASK)[0]["parked"], "the person answered its question: the step is tried again")

    def test_a_reviewers_refusal_parks_no_step(self) -> None:  # autorun fence, review round 1: only a worker's step is parked
        self.prepare()
        self.on()
        self.child()
        update_state(self.root, "vscode", SESSION, lambda state: state.setdefault("subagents", {}).setdefault("active", []).append({"agent_id": "agent-reviewer-1", "at": "2026-12-17T00:00:00+00:00", "agent_type": "reviewer", "child_session_id": CHILD}))  # as the parent records a reviewer
        data = pre_tool(CHILD, "run_in_terminal", {"command": "rm -r build", "explanation": "t", "isBackground": False})
        data["cwd"] = str(self.root)  # not a target repository: most writes there are refused, never held
        self.assertEqual(self.decision(self.hook(data)), "deny")
        self.assertFalse(any(step["parked"] for step in autorun.steps_of(self.root, TASK)))

    def test_a_reply_with_refused_and_no_done_is_not_done_in_the_ledger(self) -> None:
        self.assertEqual(autorun.reply_result("REFUSED: rm -r build | 删除文件"), "parked")
        self.assertEqual(autorun.reply_result("DONE: x | files: a | check: none\nREFUSED: DEV/b.sql | held"), "done")

    def test_a_workers_write_to_an_outside_system_parks_its_step_too(self) -> None:  # walk of 2026-12-21, K8: `external`, not `worker-held`
        self.prepare()
        tasklife.link(self.root, NAME, "demo:7", True)
        tasklife.set_allow(self.root, NAME, "links", False, interactive=True)  # smars-beta opens a ticket when it is linked: the person closed them, so the write is held
        self.on()
        self.call()
        self.child()
        with task_ops.locked(self.root, TASK) as state:  # the subagent's first prompt binds it to its call
            next(iter(state["autorun"]["calls"].values()))["agent"] = CHILD
        toolpacks.add(self.root, str(support.FIXTURE_PACKS / "demotracker"))
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {"demo": {"type": "demotracker", "env": "none", "project": "DEMO"}}}), encoding="utf-8")
        line = "demotracker --project DEMO set-state 7 Done"
        data = pre_tool(CHILD, "run_in_terminal", {"command": line, "explanation": "t", "isBackground": False})
        data["cwd"] = str(self.root)
        first = "demotracker --project DEMO comment 7 --text x"
        for command in (first, line, first):
            data["tool_input"]["command"] = command
            self.assertEqual(self.decision(self.hook(data)), "deny")
        self.assertEqual(autorun.blocked_of(self.root, TASK), [], "the worker is still at work")
        self.end("DONE: wrote the files | files: a | check: none\nREFUSED: " + line + " | needs approval", agent_id=CHILD)  # there is no other way to a write outside: a `DONE:` beside the refusal does not close it
        one, left = sorted(autorun.blocked_of(self.root, TASK), key=lambda item: item["command"])
        self.assertEqual(one["command"], first, "every command of the step, each once")
        for reply, done in (("DONE: a", True), ("DONE: a\nREFUSED: x | y", False), ("DONE: a\nQUESTION: x | took: none", False), ("DONE: a\nQUESTION: x | took: UTC", True), ("QUESTION: x", False)):
            self.assertEqual(autorun.said_done({"outside": 1}, reply), done, reply)
        self.assertEqual((left["step"], left["command"], left["whole"]), (1, line, True))
        self.assertTrue(left["why"])

    def test_a_step_with_a_refused_outside_write_is_still_listed_after_the_persons_stop(self) -> None:  # K1 with K8: the Stop ends the call without a reply
        self.prepare()
        self.on()
        self.call()
        self.child()
        with task_ops.locked(self.root, TASK) as state:
            next(iter(state["autorun"]["calls"].values()))["agent"] = CHILD
        autorun.park_held_call(self.root, TASK, "run_in_terminal", "demotracker comment 7 --text x", call=1)
        autorun.halt(self.root, TASK)
        out = self.hook(pre_tool(CHILD, "Bash", {"command": "echo after"}))
        self.assertEqual(self.decision(out), "deny")
        self.assertIsNone(autorun.stopping(self.data()), "the refused call ended the worker's call")
        self.assertEqual([item["command"] for item in autorun.blocked_of(self.root, TASK)], ["demotracker comment 7 --text x"], "the call after the Stop is not listed")

    def test_park_held_call_unit(self) -> None:
        self.prepare()
        self.on()
        autorun.park_held_call(self.root, TASK, "bash", "x" * 500 + "\n second line")
        item = self.questions()[0]
        self.assertEqual(item["id"], "H1", "a held line has no Q number: it is no question (autorun fence)")
        self.assertIn("- [ ] H1 (step ", (self.task / "QUESTIONS.md").read_text(encoding="utf-8"))
        self.assertLessEqual(len(item["text"]), len("[held: bash] ") + autorun.HELD_SHOWN)
        self.assertNotIn("\n", item["text"])
        (self.task / "QUESTIONS.md").write_text("# Open questions\n\n- [x] Q7 (step 2) 时区？ | took: UTC | answer: UTC\n", encoding="utf-8")
        autorun.park_held_call(self.root, TASK, "bash", "az devops update", denied=False)
        self.assertEqual([item["id"] for item in self.questions()], ["Q7", "H8"], "one count for both kinds")
        self.assertEqual(autorun.tally_of(self.root, TASK)["held"], 2)
        self.assertTrue((self.task / "QUESTIONS.md").read_text(encoding="utf-8").rstrip().endswith("| took: held"))
        self.assertTrue(all(item["held"] and item["open"] for item in self.questions() if item["id"] != "Q7"))
        autorun.park_held_call(Path("/nonexistent/x"), "no/task", "bash", "x")  # never raises

    def test_parallel_tally_adds_lose_nothing(self) -> None:
        """(hook concurrency) Tool calls of one session are judged at once: the tally file has a lock of its own."""
        import sys
        import threading

        self.prepare()
        self.on()
        before = sys.getswitchinterval()
        sys.setswitchinterval(1e-6)
        self.addCleanup(sys.setswitchinterval, before)
        for _round in range(3):
            barrier = threading.Barrier(16)

            def work(number: int) -> None:
                barrier.wait(30)
                autorun.tally_add(self.root, TASK, "files", f"f{_round}-{number}.sql")
                autorun.tally_add(self.root, TASK, "denied")

            threads = [threading.Thread(target=work, args=(number,)) for number in range(16)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(60)
            found = autorun.tally_of(self.root, TASK)
            self.assertEqual(sorted(name for name in found["files"] if name.startswith(f"f{_round}-")), sorted(f"f{_round}-{number}.sql" for number in range(16)))
            self.assertEqual(found["denied"], 16 * (_round + 1))

    def test_parallel_held_calls_make_one_line_each_and_the_same_call_one_line(self) -> None:
        import sys
        import threading

        self.prepare()
        self.on()
        before = sys.getswitchinterval()
        sys.setswitchinterval(1e-6)
        self.addCleanup(sys.setswitchinterval, before)

        def run(summaries: List[str]) -> None:
            barrier = threading.Barrier(len(summaries))

            def work(text: str) -> None:
                barrier.wait(30)
                autorun.park_held_call(self.root, TASK, "bash", text)

            threads = [threading.Thread(target=work, args=(text,)) for text in summaries]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(60)

        run([f"distinct call {number}" for number in range(8)])
        found = self.questions()
        self.assertEqual(sorted(item["text"] for item in found), sorted(f"[held: bash] distinct call {number}" for number in range(8)))
        self.assertEqual(sorted(item["id"] for item in found), sorted(f"H{number}" for number in range(1, 9)))
        (self.task / "QUESTIONS.md").unlink()
        run(["the same call"] * 8)
        self.assertEqual(len(self.questions()), 1)


class NothingWhenOffTests(HookCase):
    def test_no_file_of_the_task_is_touched_when_autorun_is_off(self) -> None:
        self.prepare()
        self.child()
        before = self.snapshot()
        data = self.data()
        self.call()
        self.hook(subagent_start(SESSION, "worker"))
        self.end()
        self.ask()
        self.hook(post_tool(SESSION, "ask_user", ASK, "a"))
        self.write("../../../../.harness/policies/gate.json", session=CHILD)
        self.write("DEV/a.sql", session=CHILD)
        self.stop()
        self.maxDiff = None
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.data()["autorun"] if "autorun" in self.data() else None, data.get("autorun"))

    def ask(self) -> Dict[str, Any]:
        return self.hook(pre_tool(SESSION, "ask_user", ASK))
