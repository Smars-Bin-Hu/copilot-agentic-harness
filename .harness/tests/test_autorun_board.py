"""autorun 1.8, step 9: the Start form, the Start order, Stop, the run card, and the Trace of a run.

The server tests run the board with a link to a fake host (as test_chatsend does) that has one chat of this folder and a model list with a Claude and a GPT model.
"""

from __future__ import annotations

import io
import json
import os
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest import mock

import support  # noqa: F401 - the engine on sys.path
from support import HarnessTestCase
from taskcase import TASK
from test_chatsend import HAIKU, ROOT_STATE, SendCase
import test_chatsend
from test_vslink import until

from core import autorunfiles, logs, tasks
from modules.task import autorun, autorun_board, autorun_start, task as task_ops, taskagents, taskreview, tasktrace, vslink

TODO = "# TODO\n\n- [ ] edit a.sql (model: claude-sonnet-5.5)\n- [ ] write the test note\n"
GPT = {"id": "gpt-6-luna", "name": "GPT 6 Luna", "policyState": "enabled", "configSchema": {"properties": {"thinkingLevel": {"enum": ["low", "medium"], "default": "low"}}}}
SONNET = {"id": "claude-sonnet-5.5", "name": "Claude Sonnet 5.5", "policyState": "enabled"}
MODELS = {"agents": [{"provider": ROOT_STATE["agents"][0]["provider"], "models": [GPT, SONNET, HAIKU]}]}


class BoardCase(SendCase):
    """The board with a bound idle chat, a task ready for autorun, and a paired browser."""

    def setUp(self) -> None:
        for patch in (mock.patch.object(test_chatsend, "ROOT_STATE", MODELS), mock.patch.object(vslink, "RELAY_EVERY", 0.05), mock.patch.object(autorun_start, "COMPACT_SETTLE", 0.2),
                      mock.patch.object(vslink.VsLink, "_place_wake", lambda self, task: {"chat": "compact", "reason": "warm_full"})):  # 1.9.6: the Start order compacts only when the routing line says so; here it does (the other way is tested in test_barrier)
            patch.start()
            self.addCleanup(patch.stop)
        super().setUp()
        self.approve_plan()
        (self.root / TASK / "TODO.md").write_text(TODO, encoding="utf-8")
        self.prompt("[review]=1 go")
        self.agent_stopped()

    def body(self, **fields: Any) -> Dict[str, Any]:
        """The three picks (AUTORUN-API section 2), no code."""
        return {"main_model": "claude-haiku-5.5", "worker_model": "claude-sonnet-5.5", "compact_percent": 70, **fields}

    def start(self, **fields: Any) -> Any:
        """Switch autorun on the one way left: `POST /api/subagents` with `autorun: true` and the three picks (`fields` change or drop them). The answer is `{result: {...}}` or `{error}`."""
        return self.post("/api/subagents", {"autorun": True, **self.body(**fields)})

    def models_me(self) -> None:
        """Harness cost optimization off: the person picks, by the setting the page writes."""
        self.assertEqual(self.request("POST", "/api/language", {"models": "me"}, cookie=self.cookie)[0], 200)

    def sends(self) -> List[Dict[str, Any]]:
        return [item["action"] for item in self.dispatched() if item["action"].get("type") == "chat/turnStarted"]

    def config_actions(self) -> List[Dict[str, Any]]:
        return [item["action"] for item in self.dispatched() if item["action"].get("type") == "chat/configChanged"]

    def idle(self) -> None:
        """The turn the board started ends (1.9.6: the Start order follows the turn of its `/compact`, as the host reports it: the size after it, no output), and the chat is idle."""
        started = self.sends()
        if started:
            turn = started[-1]["turnId"]
            self.host.push({"jsonrpc": "2.0", "method": "action", "params": {"channel": "ahp-chat:/abc", "action": {"type": "chat/usage", "turnId": turn, "usage": {"model": "gpt-6-luna", "inputTokens": 5, "outputTokens": 0}}}})
            self.host.push({"jsonrpc": "2.0", "method": "action", "params": {"channel": "ahp-chat:/abc", "action": {"type": "chat/turnComplete", "turnId": turn, "duration": 5}}})
        self.items[0]["status"] = 1
        self.host.push({"jsonrpc": "2.0", "method": "root/sessionSummaryChanged", "params": {"session": "ahp-session:/abc", "changes": {"status": 1}}})


class OwnKeyTests(unittest.TestCase):
    """1.10 (Copilot CLI way): a model of the person's own API key is listed as `anthropic/claude-...`. It counts as a Claude model, and where the list holds such models a default is one of them."""

    # as the link holds them: `ahp.models_of` over the root state the bridge writes
    LIST = autorun_board.ahp.models_of({"agents": [{"provider": autorun_board.ahp.LOCAL_PROVIDER, "models": [
        {"id": ident, "name": ident, "policyState": "enabled", "_meta": {"source": "byok" if "/" in ident else "copilot"}}
        for ident in ("gpt-6-luna", "claude-sonnet-5.5", "claude-haiku-5.5", "anthropic/claude-sonnet-5-5", "anthropic/claude-haiku-5-5")]}]})

    def test_a_model_of_the_api_key_is_a_claude_model_and_may_run_autorun(self) -> None:
        self.assertEqual([item["id"] for item in autorun_board.claude_models(self.LIST)], ["claude-sonnet-5.5", "claude-haiku-5.5", "anthropic/claude-sonnet-5-5", "anthropic/claude-haiku-5-5"])
        options = autorun_board.options_of(Path("."), {"main_model": "anthropic/claude-haiku-5-5", "worker_model": "anthropic/claude-sonnet-5-5"}, self.LIST)
        self.assertEqual((options["manager_model"]["id"], options["worker"]), ("anthropic/claude-haiku-5-5", {"default": "anthropic/claude-sonnet-5-5"}))
        with self.assertRaises(autorun_board.CommandError):
            autorun_board.options_of(Path("."), {"main_model": "gpt-6-luna"}, self.LIST)

    def test_the_defaults_are_models_of_the_api_key_where_the_list_holds_any(self) -> None:
        self.assertEqual(autorun_board.pick_first(autorun_board.suggested(autorun_board.claude_models(self.LIST)), autorun_board.MANAGER_FIRST), "anthropic/claude-haiku-5-5")
        self.assertEqual(autorun_board.worker_suggestion(self.LIST, []), "anthropic/claude-sonnet-5-5")
        plain = [item for item in self.LIST if item["source"] == "copilot"]
        self.assertEqual(autorun_board.worker_suggestion(plain, []), "claude-sonnet-5.5")


class StartTests(BoardCase):
    def test_the_form_offers_claude_models_only_no_spend_choice_and_the_open_steps(self) -> None:
        status, data, _headers = self.post("/api/autorun/on", {"step": "preview"})
        self.assertEqual(status, 200, data)
        self.assertEqual([item["id"] for item in data["manager_models"]], ["claude-sonnet-5.5", "claude-haiku-5.5"])
        self.assertEqual((data["manager_default"], data["worker_default"]), ("claude-haiku-5.5", "claude-sonnet-5.5"))  # the model the steps name is the worker's default
        self.assertNotIn("budget", data, "no spend limit is asked: it is the task's")
        self.assertEqual([(item["n"], item["model"]) for item in data["steps"]], [(1, "claude-sonnet-5.5"), (2, "")])
        self.assertEqual((data["problems"], data["ask"], data["screen"]), ([], "", []), "no code is asked: nothing to read before the picks")
        self.assertIs(data["cost_optimization"], True)
        self.assertEqual(self.request("POST", "/api/language", {"models": "me"}, cookie=self.cookie)[0], 200)
        self.assertIs(self.post("/api/autorun/on", {"step": "preview"})[1]["cost_optimization"], False)
        self.assertIn("gpt-6-luna", [item["id"] for item in data["models"]])
        self.assertFalse(self.data().get("autorun"))  # a preview switches nothing on

    def test_a_gpt_scheduler_model_is_refused_and_nothing_is_switched_on(self) -> None:
        status, data, _headers = self.start(main_model="gpt-6-luna")
        self.assertEqual(status, 409)
        self.assertIn("Claude", data["error"])
        status, data, _headers = self.start(main_model="nothing-like-it")
        self.assertEqual(status, 409)
        status, data, _headers = self.start(worker_model="not-listed")
        self.assertEqual(status, 409)
        for bad in ({"compact_percent": 120}, {"compact_percent": 0}, {"compact_percent": "70"}):
            self.assertEqual(self.start(**bad)[0], 409, bad)
        self.assertFalse(self.data().get("autorun"))
        self.assertEqual((self.sends(), self.config_actions()), ([], []))

    def test_a_start_that_is_refused_stores_no_review_workers_or_credits_and_a_stop_that_cannot_be_done_neither(self) -> None:
        """Row 7: `POST /api/subagents` looks at what the start needs (open task, a chat to set up, an open step, an approved plan) before it stores the three switches. 1.9.2 (F4): when what is missing is a plan, its approval or a step, only autorun
        is refused (the answer is 200 with `refused`, and the other switches are stored); any other refusal (a live run, a pick, no chat) is still `{error}` with 409 and nothing stored."""
        before = (self.data().get("review"), self.data().get("subagents"))
        switches = {"review": 2, "workers": 3, "credits": 50}
        (self.root / TASK / "TODO.md").write_text("# TODO\n\n- [x] edit a.sql\n- [x] write the test note\n", encoding="utf-8")  # no open step
        status, data, _headers = self.post("/api/subagents", {"autorun": True, **self.body(), **switches})
        self.assertEqual(status, 200, data)  # 1.9.2 (F4): what autorun lacks refuses autorun only; the other switches the person set are stored
        refused = data["result"]["refused"]
        self.assertEqual(refused["needs"], ["todo"])
        self.assertEqual(refused["autorun"].splitlines()[0], autorun.say("autorun.cannot"))
        self.assertNotIn("harness", refused["autorun"], "no command on the board")
        self.assertIn("TODO.md", refused["ask"], "the button asks the agent for the steps")
        self.assertIn(autorun.say("autorun.page.need.todo"), refused["autorun"])
        self.assertEqual((self.data()["review"]["n"], self.data()["subagents"]["workers"], self.data()["subagents"]["credits"]), (2, 3, 50), "the others were stored")
        self.assertFalse(self.data().get("autorun"), "autorun stayed off")
        self.assertEqual(data["result"]["subagents"]["autorun"], "off")
        self.assertEqual(self.sends(), [])
        with task_ops.locked(self.root, TASK) as held:  # back to what it was for the next part
            for key, value in zip(("review", "subagents"), before):
                if value is None:
                    held.pop(key, None)
                else:
                    held[key] = value
        (self.root / TASK / "TODO.md").write_text(TODO, encoding="utf-8")
        status, data, _headers = self.post("/api/subagents", {"autorun": False, **switches})  # no run to stop
        self.assertEqual((status, data["error"]), (409, autorun.say("autorun.off.not_on", name=task_ops.name_of(TASK))))
        self.assertEqual((self.data().get("review"), self.data().get("subagents")), before, "nothing was stored")
        self.assertFalse(self.data().get("autorun"))
        status, data, _headers = self.post("/api/subagents", {"autorun": True, **self.body(), **switches})  # what is looked at holds: it starts and the switches are stored
        self.assertEqual(status, 200, data)
        self.assertEqual((self.data()["review"]["n"], self.data()["subagents"]["workers"], self.data()["subagents"]["credits"]), (2, 3, 50))
        again = {"review": 0, "workers": 1, "credits": 5}  # a run that is on (or waits for answers) is not started again, and its switches stay
        for state in ("on", "questions"):
            with task_ops.locked(self.root, TASK) as data:
                data["autorun"]["state"] = state
            status, data, _headers = self.post("/api/subagents", {"autorun": True, **self.body(), **again})
            self.assertEqual((status, data["error"]), (409, autorun.say("autorun.on.live", name=task_ops.name_of(TASK))), state)
            self.assertEqual((self.data()["review"]["n"], self.data()["subagents"]["workers"], self.data()["subagents"]["credits"]), (2, 3, 50), state)

    def test_what_autorun_lacks_is_said_in_the_boards_words_and_the_terminals_words_stay_for_the_terminal(self) -> None:
        """1.9.2 (F4): a task with no plan (a light one has none): no command on the board, a way to ask the agent; the window learns it on opening and from the refusal."""
        (self.root / TASK / "PLAN.md").unlink()
        data = task_ops.read(self.root, TASK)
        self.assertEqual(autorun.needs(self.root, TASK, data), ["plan"])
        page, terminal = autorun.requirements(self.root, TASK, data, page=True), autorun.requirements(self.root, TASK, data)
        self.assertEqual(page, [autorun.say("autorun.page.need.plan")])
        self.assertIn("approve-plan", terminal[0], "the terminal keeps its commands")
        for text in page + [autorun.ask_text(["plan"]), autorun.ask_text(["todo"])]:
            self.assertNotIn("harness", text)
            self.assertNotRegex(text, r"approve-plan|upgrade --tier")
        self.assertEqual((autorun.ask_text(["approval"]), autorun.ask_text(["round"])), ("", ""), "the approval is the person's, a promoted round is a new round: no button")
        status, view, _headers = self.request("GET", "/api/subagents?task=" + TASK, cookie=self.cookie)
        self.assertEqual(status, 200, view)
        found = view["status"]["autorun_needs"]
        self.assertEqual((found["needs"], found["words"], found["ask"]), (["plan"], page, autorun.ask_text(["plan"])))
        self.assertEqual(self.post("/api/autorun/on", {"step": "preview"})[1]["problems"], page, "the Start form says it the same way")
        status, data, _headers = self.post("/api/subagents", {"autorun": True, **self.body(), "workers": 2})
        self.assertEqual((status, data["result"]["refused"]["needs"], self.data()["subagents"]["workers"]), (200, ["plan"], 2))
        self.assertNotIn("approve-plan", data["result"]["refused"]["autorun"])

    def test_the_plans_connections_say_what_the_window_offers(self) -> None:
        """The plan's `Connections:` line: no readable line is for the agent to write (a button asks it); a name that is not open is for the person (the Open connections button). One need code for both."""
        from taskcase import PLAN_BARE
        from support import use_packs

        use_packs(self.root, "sqlserver")
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {"orders-dev": {"type": "sqlserver", "env": "dev", "host": "localhost", "port": "14332", "auth": "sql"}}}), encoding="utf-8")
        plan = self.root / TASK / "PLAN.md"
        for text, line_missing in (("", True), ("\nConnections: orders-dev\n", False)):
            plan.write_text(PLAN_BARE + text, encoding="utf-8")
            if text:
                code = tasks.plan_digest(self.root, TASK)[:6]
                task_ops.approve_plan(self.root, TASK, reader=lambda _asked: code, interactive=True, out=io.StringIO())
            status, view, _headers = self.request("GET", "/api/subagents?task=" + TASK, cookie=self.cookie)
            found = view["status"]["autorun_needs"]
            self.assertIn("conn", found["needs"], text)
            self.assertEqual((bool(found["ask"]), found["conns"]), (line_missing, not line_missing), text)
            self.assertNotIn("task conns", " ".join(found["words"]), "the board's words name no command")
            if not line_missing:
                self.assertIn("orders-dev", " ".join(found["words"]))

    def test_a_plan_that_is_ready_has_no_needs_and_a_live_run_has_none_to_show(self) -> None:
        status, view, _headers = self.request("GET", "/api/subagents?task=" + TASK, cookie=self.cookie)
        self.assertEqual((status, view["status"].get("autorun_needs")), (200, None))

    def test_an_unpaired_browser_is_refused_and_a_code_is_not_looked_at(self) -> None:
        self.assertEqual(self.request("POST", "/api/autorun/on", {"task": TASK, "step": "preview"})[0], 403)
        self.assertEqual(self.request("POST", "/api/subagents", {"task": TASK, "autorun": True, **self.body()})[0], 403)
        self.assertEqual(self.request("POST", "/api/autorun/stop", {"task": TASK})[0], 403)
        self.assertEqual(self.request("GET", "/api/autorun?task=" + TASK)[0], 403)
        self.assertEqual(self.config_actions(), [])
        status, data, _headers = self.start(code="nope")  # a page that still sends one: it changes nothing
        self.assertEqual((status, data["result"]["subagents"]["autorun"]), (200, "on"))

    def test_the_old_act_is_gone_it_answers_409_with_the_message_that_names_the_subagents_window_and_changes_nothing(self) -> None:
        for body in ({"step": "act", **self.body()}, {"step": "act"}, self.body(), {}):
            status, data, _headers = self.post("/api/autorun/on", body)
            self.assertEqual((status, data["ok"], data["error"]), (409, False, autorun.say("autorun.board.moved")), body)
        self.assertIn("/api/subagents", autorun.say("autorun.board.moved"))
        self.assertFalse(self.data().get("autorun"))
        self.assertEqual((self.sends(), self.config_actions()), ([], []))
        self.assertEqual(self.post("/api/autorun/on", {"step": "preview"})[0], 200, "the preview stays")

    def test_in_mode_me_a_missing_pick_is_refused_by_name_and_nothing_starts(self) -> None:
        self.models_me()
        for left_out, missing in (("main_model", "main_model"), ("worker_model", "worker_model"), ("compact_percent", "compact_percent")):
            body = self.body()
            body.pop(left_out)
            status, data, _headers = self.post("/api/subagents", {"autorun": True, **body})
            self.assertEqual(status, 409, left_out)
            self.assertEqual(data["error"], autorun.say("subagents.deny.picks", missing=missing), left_out)
        status, data, _headers = self.post("/api/subagents", {"autorun": True})
        self.assertEqual(data["error"], autorun.say("subagents.deny.picks", missing="main_model, worker_model, compact_percent"))
        self.assertFalse(self.data().get("autorun"))
        self.assertEqual((self.sends(), self.config_actions()), ([], []))
        self.assertEqual(self.start()[0], 200)  # all three: on

    def test_with_cost_optimization_on_no_pick_is_needed_and_the_start_order_names_the_routings_model(self) -> None:
        status, data, _headers = self.post("/api/subagents", {"autorun": True})
        self.assertEqual((status, data["result"]["subagents"]["autorun"], data["result"]["autorun"]["picks"]), (200, "on", {"main_model": "auto", "worker_model": "auto", "compact_percent": "auto", "cost_optimization": True}))
        self.assertEqual(autorun.config_of(self.root, TASK)["manager_model"], {"id": "auto"})
        self.assertTrue(until(lambda: [item for item in self.sends() if item["message"]["text"] == "/compact"]))
        self.idle()
        self.assertTrue(until(lambda: len(self.sends()) == 2), self.vs.status())
        self.assertEqual(self.sends()[1]["message"]["text"], "/harness-autorun")
        self.assertEqual(self.sends()[1]["message"]["model"]["id"], "claude-sonnet-5.5", "`auto`: the routing picks; review is on, so the flow model hands out the steps")

    def test_the_routing_picks_are_stored_and_the_start_order_names_the_flow_model(self) -> None:
        status, data, _headers = self.post("/api/subagents", {"autorun": True})
        self.assertEqual(status, 200)
        found = autorun.config_of(self.root, TASK)["picked"]
        shown = data["result"]["subagents"]["picked"]  # the status of the answer says what the routing chose, beside `picks`
        self.assertEqual(shown, {key: value for key, value in found.items() if key != "main_message"})
        self.assertEqual(shown, autorun.status(self.root, TASK)["picked"])
        status, again, _headers = self.request("GET", "/api/subagents?task=" + TASK, cookie=self.cookie)
        self.assertEqual((status, again["status"]["picked"]), (200, shown), "GET /api/subagents: the same")
        self.assertEqual(taskagents.of(self.root, TASK, self.data())["subagents"]["picked"], shown, "the task row: the same")  # made from the host's list and the chat, as the board saw them
        self.assertEqual({name: found[name]["model"] for name in ("worker", "reviewer")}, {"worker": "claude-sonnet-5.5", "reviewer": "claude-sonnet-5.5"})  # this host lists no strong model: the flow model, as before
        self.assertEqual(autorun.status(self.root, TASK)["picked"]["worker"]["reason"], "level")
        self.assertTrue(until(lambda: [item for item in self.sends() if item["message"]["text"] == "/compact"]))
        self.idle()
        self.assertTrue(until(lambda: len(self.sends()) == 2), self.vs.status())
        sent = self.sends()[1]["message"]
        self.assertEqual(found["main"]["reason"], "flow")  # review is on ([review]=1)
        if found["main"]["model"] != found["chat"]:
            self.assertEqual(sent["model"]["id"], found["main"]["model"])
        else:
            self.assertNotIn("model", sent, "the chat already runs the flow model: nothing to change")
        self.assertEqual((found["chat"], sent["model"]["id"]), ("gpt-6-luna", "claude-sonnet-5.5"))  # the chat ran a model of no tier: the run goes to the flow model

    def test_the_old_field_names_are_still_read(self) -> None:
        body = {"autorun": True, "manager_model": "claude-haiku-5.5", "worker": {"default": "claude-sonnet-5.5"}, "compact_percent": 70}
        self.assertEqual(self.post("/api/subagents", body)[0], 200)
        self.assertEqual((autorun.config_of(self.root, TASK)["manager_model"]["id"], autorun.config_of(self.root, TASK)["worker"]["default"]), ("claude-haiku-5.5", "claude-sonnet-5.5"))

    def test_haiku_is_accepted_the_options_are_kept_and_the_start_order_runs_on_the_chat_as_it_is(self) -> None:
        status, data, _headers = self.start()
        self.assertEqual((status, data["result"]["subagents"]["autorun"]), (200, "on"))
        made = autorun.config_of(self.root, TASK)
        self.assertEqual(made["manager_model"]["id"], "claude-haiku-5.5")
        self.assertEqual(made["manager_model"]["config"]["thinkingLevel"], "low")
        self.assertEqual((made["worker"]["default"], made["worker"]["allowed"], made["compact_percent"], made["budget"]),
                         ("claude-sonnet-5.5", ["claude-sonnet-5.5"], 70, None))
        self.assertNotIn("minutes", made)
        self.assertFalse(self.config_actions())  # no Allow all: the chat is not set to anything (hook extension)
        self.assertTrue(until(lambda: [item for item in self.sends() if item["message"]["text"] == "/compact"]))  # the chat has history: compact
        self.assertEqual(self.sends()[0]["message"].get("model"), None)
        self.assertFalse(until(lambda: len(self.sends()) > 1, 0.6))  # nothing else is sent while it compacts (the relay waits too)
        self.idle()  # the compaction is over
        self.assertTrue(until(lambda: len(self.sends()) == 2), self.vs.status())
        first = self.sends()[1]["message"]
        self.assertEqual(first["text"], "/harness-autorun")
        self.assertEqual(first["model"]["id"], "claude-haiku-5.5")
        self.assertEqual(first["model"]["config"]["thinkingLevel"], "low")
        self.assertEqual(self.run_state()["state"], "on")

    def run_state(self) -> Dict[str, Any]:
        return self.data()["autorun"]


class StopTests(BoardCase):
    def test_stop_turns_autorun_off_as_the_person_and_stops_the_turn_of_the_chat(self) -> None:
        self.assertEqual(self.start()[0], 200)
        self.assertTrue(until(lambda: [item for item in self.sends() if item["message"]["text"] == "/compact"]), self.vs.status())  # a turn runs now
        self.busy()  # and the host says so
        status, data, _headers = self.post("/api/autorun/stop", {})
        self.assertEqual((status, data["ok"], data["autorun"], data["chat_stopped"]), (200, True, "off", True))
        run = self.data()["autorun"]
        self.assertEqual((run["state"], run["stopped"]["why"]), ("off", "person"))
        self.assertIn("halt", self.data())  # K1: the worker that runs is stopped too
        self.assertTrue(until(lambda: [item for item in self.dispatched() if item["action"].get("type") == "chat/turnCancelled"]))
        self.idle()
        self.assertFalse(until(lambda: len(self.sends()) > 1, 0.8))  # the order was dropped and the relay finds autorun off: nothing wakes the agent
        self.assertEqual(self.post("/api/autorun/stop", {})[0], 409)  # it is off already

    def test_stop_with_no_turn_running_still_turns_autorun_off(self) -> None:
        with task_ops.locked(self.root, TASK) as data:
            data["autorun"] = {"state": "on", "started_at": datetime.now(timezone.utc).isoformat(), "steps": 0}
        status, data, _headers = self.post("/api/autorun/stop", {})
        self.assertEqual((status, data["autorun"], data["chat_stopped"]), (200, "off", False))
        self.assertEqual(self.data()["autorun"]["stopped"]["why"], "person")
        self.assertIn("halt", self.data())  # K1: a background worker may run with no turn of the main chat


class CardTests(BoardCase):
    def put(self, *rows: Dict[str, Any]) -> None:
        for row in rows:
            autorunfiles.ledger_append(self.root, TASK, row)

    def test_the_card_is_the_status_and_the_ledger_paired_by_call(self) -> None:
        self.assertEqual(self.start()[0], 200)
        now = datetime.now(timezone.utc)
        at = lambda seconds: (now + timedelta(seconds=seconds)).isoformat()  # noqa: E731
        self.put({"event": "start", "call": 1, "at": at(1), "step": 1, "text": "edit a.sql", "model": "claude-sonnet-5.5"},
                 {"event": "end", "call": 1, "at": at(30), "result": "done", "credits": 4.5, "files": ["DEV/a.sql"], "denied": 1, "held": 2},
                 {"event": "start", "call": 2, "at": at(40), "step": 2, "text": "write the test note", "model": "claude-sonnet-5.5"})
        status, data, _headers = self.request("GET", "/api/autorun?task=" + TASK, cookie=self.cookie)
        self.assertEqual(status, 200, data)
        card = data["card"]
        self.assertEqual((card["autorun"], card["show"], card["total"], card["left"], card["done"], card["parked"]), ("on", True, 2, 2, 0, 0))
        self.assertEqual((card["budget_add"], card["task_credits"]), (None, None))
        self.assertEqual([(row["call"], row["step"], row["result"], row["held"], row["denied"], row["credits"]) for row in card["rows"]], [(1, 1, "done", 2, 1, 4.5), (2, 2, "running", 0, 0, None)])
        self.assertEqual(card["current"]["n"], 2)  # the step of the call that runs
        for gone in ("left_s", "max_steps"):
            self.assertNotIn(gone, card, "no time or step cap")
        self.assertEqual((card["questions_open"], card["questions_file"]), (0, ""))
        self.assertEqual(card["warnings"], [])
        self.post("/api/autorun/stop", {})
        card = self.request("GET", "/api/autorun?task=" + TASK, cookie=self.cookie)[1]["card"]
        self.assertEqual((card["autorun"], card["show"], card["stopped"]["why"]), ("off", True, "person"))
        self.assertTrue(card["stopped"]["text"])
        self.assertIsNone(card["current"])

    def test_the_card_carries_the_checkpoint_that_is_checked_now_with_review_and_used(self) -> None:
        (self.root / TASK / "TODO.md").write_text("# TODO\n\n- [x] edit a.sql [check]\n- [ ] write the test note\n", encoding="utf-8")
        self.assertEqual(self.start()[0], 200)
        card = self.request("GET", "/api/autorun?task=" + TASK, cookie=self.cookie)[1]["card"]
        self.assertEqual(card["checkpoint"], {"after": 1, "kind": "review", "n": 1, "used": 0, "checks_max": 3, "passes": 0, "verdict": "open", "review": 1})
        taskreview.set_by_person(self.root, TASK, 0, interactive=True)
        card = self.request("GET", "/api/autorun?task=" + TASK, cookie=self.cookie)[1]["card"]
        self.assertEqual((card["checkpoint"]["kind"], card["checkpoint"]["review"], card["checkpoint"]["n"], card["checkpoint"]["checks_max"]), ("self", 0, 1, 3), "review 0 is a self-check")
        taskreview.self_check(self.root, TASK, "PASS", "read it")
        card = self.request("GET", "/api/autorun?task=" + TASK, cookie=self.cookie)[1]["card"]
        self.assertEqual((card["checkpoint"]["after"], card["checkpoint"]["verdict"]), (2, "todo"), "the first passed: the next one is shown")

    def test_the_rows_of_an_earlier_run_are_left_out_and_a_task_with_no_run_shows_no_card(self) -> None:
        card = self.request("GET", "/api/autorun?task=" + TASK, cookie=self.cookie)[1]["card"]
        self.assertEqual((card["show"], card["has_run"], card["rows"]), (False, False, []))
        self.put({"event": "start", "call": 1, "at": "2020-01-01T00:00:00+00:00", "step": 1, "text": "old", "model": "m"}, {"event": "end", "call": 1, "at": "2020-01-01T00:01:00+00:00", "result": "done"})
        self.assertEqual(self.start()[0], 200)
        self.assertEqual(self.request("GET", "/api/autorun?task=" + TASK, cookie=self.cookie)[1]["card"]["rows"], [])

    def test_a_hundred_steps_and_a_long_text_are_cut_to_what_a_card_lists(self) -> None:
        rows = []
        for call in range(1, 351):
            rows += [{"event": "start", "call": call, "at": "2999-01-01T00:00:00+00:00", "step": call, "text": "x" * 300, "model": "m"}, {"event": "end", "call": call, "at": "2999-01-01T00:00:01+00:00", "result": "done"}]
        self.put(*rows)
        with task_ops.locked(self.root, TASK) as data:
            data["autorun"] = {"state": "off", "started_at": "2000-01-01T00:00:00+00:00", "stopped": {"why": "done", "at": datetime.now(timezone.utc).isoformat()}}
        card = self.request("GET", "/api/autorun?task=" + TASK, cookie=self.cookie)[1]["card"]
        self.assertEqual((len(card["rows"]), card["rows_cut"], len(card["rows"][0]["text"])), (autorun_board.ROWS_SHOWN, 350 - autorun_board.ROWS_SHOWN, autorun_board.TEXT_SHOWN))


class OrderTests(unittest.TestCase):
    """`autorun_start.step` with a made chat and a fake `do`: the order of the stages, the warning, the failures."""

    def setUp(self) -> None:
        self.sent: List[Any] = []
        self.answer: Optional[BaseException] = None

    def do(self, kind: str, text: str, model: Optional[Dict[str, Any]], plan: Optional[Dict[str, Any]]) -> Optional[BaseException]:
        self.sent.append((kind, text, model, plan))
        return self.answer

    def test_the_model_check_is_a_warning_and_never_stops_the_run(self) -> None:
        self.assertTrue(autorun_start.same_model("claude-haiku-5.5", "claude-haiku-5.5"))
        self.assertTrue(autorun_start.same_model("claude-haiku-5.5", "Claude-Haiku-5.5-20261101"))
        self.assertFalse(autorun_start.same_model("claude-haiku-5.5", "gpt-6-luna"))
        self.assertFalse(autorun_start.same_model("claude-haiku-5.5", ""))
        turn = {"id": "t2", "message": {"text": "/harness-autorun"}, "usage": {"model": "gpt-6-luna"}}
        self.assertEqual(autorun_start.usage_model(autorun_start.turn_of({"turns": [{"id": "t1", "message": {"text": "/harness-autorun"}}], "activeTurn": turn}, "/harness-autorun", ["t1"])), "gpt-6-luna")
        self.assertIsNone(autorun_start.turn_of({"turns": [turn]}, "/harness-autorun", ["t2"]))  # an older run's turn is not this one's


class OrderFlowTests(BoardCase):
    def test_a_first_turn_on_another_model_adds_the_warning_and_the_run_goes_on(self) -> None:
        self.assertEqual(self.start()[0], 200)
        order = {"stage": "verify", "model": {"id": "claude-haiku-5.5"}, "stage_at": datetime.now(timezone.utc).isoformat(), "before": ["t0"], "sent": "", "allow": "", "busy": False}
        state = {"turns": [{"id": "t0", "message": {"text": "/harness-autorun"}, "usage": {"model": "old"}}, {"id": "t1", "message": {"text": "/harness-autorun"}, "usage": {"model": "gpt-6-luna"}}]}
        self.vs.cancel_start(TASK)
        self.assertEqual(autorun_start.step(self.root, TASK, order, state, "busy", lambda *a: None), "done")
        run = self.data()["autorun"]
        self.assertEqual((run["state"], run["warnings"]), ("on", ["model-not-switched"]))
        self.assertEqual((run["start"]["model_wanted"], run["start"]["model_seen"]), ("claude-haiku-5.5", "gpt-6-luna"))
        card = self.request("GET", "/api/autorun?task=" + TASK, cookie=self.cookie)[1]["card"]
        self.assertEqual(card["warnings"], ["model-not-switched"])

    def test_a_chat_with_no_history_is_not_compacted_and_a_compact_that_never_ends_never_ends_the_run(self) -> None:
        self.assertEqual(self.start()[0], 200)
        self.vs.cancel_start(TASK)
        sent: List[Any] = []
        now = datetime.now(timezone.utc)
        order = autorun_start.new_order({"id": "claude-haiku-5.5"}, now)
        do = lambda kind, text, model, plan: sent.append((kind, text)) or None  # noqa: E731
        autorun_start.step(self.root, TASK, order, {"turns": []}, "idle", do, now)
        self.assertEqual((order["stage"], sent), ("send", []))
        autorun_start.step(self.root, TASK, order, {"turns": []}, "idle", do, now)
        self.assertEqual((order["stage"], sent[-1]), ("verify", ("relay", "/harness-autorun")))
        stuck = autorun_start.new_order({"id": "claude-haiku-5.5"}, now)
        stuck["stage"], stuck["sent"], stuck["stage_at"], stuck["compact_before"] = "compact", now.isoformat(), now.isoformat(), []
        running = {"turns": [{"id": "t"}], "activeTurn": {"id": "c", "message": {"text": "/compact"}}}
        for hours in (1, 24):  # 1.9.6: the order follows the turn of the `/compact`; no clock ends it
            self.assertEqual(autorun_start.step(self.root, TASK, stuck, running, "busy", do, now + timedelta(hours=hours)), "compacting")
        run = self.data()["autorun"]
        self.assertEqual((run["state"], run["stopped"]), ("on", None))


class TraceTests(HarnessTestCase):
    """The Trace of a task that had an autorun run lists every worker; another task keeps the newest 12."""

    def setUp(self) -> None:
        super().setUp()
        patcher = mock.patch.dict(os.environ, {"COPILOT_HOME": self.env["COPILOT_HOME"]})
        patcher.start()
        self.addCleanup(patcher.stop)
        tasktrace._found.clear()
        self.session = "main-session-1"
        self.created = "2026-10-31T00:00:00+00:00"
        folder = Path(self.env["COPILOT_HOME"]) / "session-state" / self.session
        folder.mkdir(parents=True, exist_ok=True)
        self.agents = [f"{index:08d}-1111-2222-3333-444444444444" for index in range(1, 25)]
        lines = [json.dumps({"type": "subagent.started", "timestamp": f"2026-10-31T01:{index:02d}:00.000Z", "agentId": agent, "data": {"agentName": "worker"}}) for index, agent in enumerate(self.agents, 1)]
        (folder / "events.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
        for index, agent in enumerate(self.agents, 1):
            path = logs.session_log_path(self.root, "vscode", agent)
            path.parent.mkdir(parents=True, exist_ok=True)
            stamp = f"2026-10-31T01:{index:02d}:10+00:00"
            row = {"surface": "vscode", "session_id": agent, "at": stamp, "event": "PreToolUse", "tool_name": "Read", "tool_kind": "read", "decision": "none"}
            path.write_text(json.dumps(row) + "\n" + json.dumps(dict(row, at=stamp.replace(":10+", ":11+"), event="PostToolUse")) + "\n", encoding="utf-8")

    def sources(self, data: Dict[str, Any]) -> int:
        return len({item.get("source") and item["at"] for item in tasktrace.of_task(self.root, data)["entries"] if item.get("source")})

    def test_every_worker_of_a_run_is_listed_and_other_tasks_keep_the_newest_twelve(self) -> None:
        plain = {"session_id": self.session, "surface": "vscode", "created_at": self.created}
        self.assertEqual(self.sources(plain), tasktrace.MAX_SUBAGENTS)
        ran = dict(plain, autorun={"state": "off", "started_at": "2026-10-31T01:00:00+00:00"})
        self.assertEqual(self.sources(ran), 24)
        self.assertEqual(len(tasktrace.subagents(self.root, self.session, 0.0)), tasktrace.MAX_SUBAGENTS)  # the default stays for the other callers
        self.assertTrue(tasktrace.has_run(ran))
        self.assertFalse(tasktrace.has_run(plain))
        self.assertFalse(tasktrace.has_run({"autorun": {"state": "off"}}))


if __name__ == "__main__":
    unittest.main()
