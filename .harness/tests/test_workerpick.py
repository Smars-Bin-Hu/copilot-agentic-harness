"""1.9.6 (step 6, Q10): the routing's pick reaches every worker call, autorun on or off; a call with another model is refused with the pick and the reason, a call with no model gets the pick put in
(`modifiedArgs`); a step's `(model: x)` wins; the worker is not capped by the main chat's model; the reviewer always runs on the strong model; the worker's agent file has the short tool list."""

from __future__ import annotations

import json
import re
from typing import Any, Dict

import support  # noqa: F401  (puts the engine on sys.path)
from support import REPO as REPO_ROOT
from taskcase import NAME, SESSION, TASK
import test_autorun_hooks as hooks

from core import config
from modules.task import autorun, modellist, subagents, subpick, thinkfacts, thinklevel


def listed(name: str, levels: Any = ("low", "medium", "high")) -> Dict[str, Any]:
    return {"id": name, "name": name, "thinking": {"levels": list(levels), "default": "medium", "labels": {}}, "context": {"sizes": [{"id": 200000}, {"id": 1000000}], "default": 200000}}


MODELS = [listed("claude-haiku-5.5", ("low", "medium")), listed("claude-sonnet-5.5"), listed("claude-opus-5.5")]
TODO = "# TODO\\n\\n- [ ] 改 a.sql (files: DEV/a.sql)\\n- [ ] 只读检查\\n- [ ] 写测试 (model: claude-haiku-5.5) (files: DEV/b.sql)\\n".replace("\\n", "\n")


class PickCase(hooks.HookCase):
    PROMPTS = ("改 a.sql: 照 PLAN 的第 1 节做", "只读检查: 看一下", "写测试: 照 PLAN 做")
    call_tool = hooks.ParallelWorkerTests.call_tool

    def start(self, mode: str = "harness") -> None:
        self.prepare(todo=TODO)
        subagents.set_by_person(self.root, NAME, workers=2, interactive=True)
        if mode == "me":
            path = self.root / ".harness" / "policies" / "user.override.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"models": "me"}), encoding="utf-8")
        modellist.save(self.root, MODELS)

    def denied(self, out: Dict[str, Any]) -> bool:
        return self.decision(out) == "deny"


class ModelListTests(PickCase):
    def test_the_list_is_saved_once_and_read_back(self) -> None:
        self.assertIsNone(modellist.load(self.root))
        self.assertTrue(modellist.save(self.root, MODELS))
        self.assertFalse(modellist.save(self.root, MODELS))  # the same list: no write
        self.assertEqual([item["id"] for item in modellist.load(self.root)], ["claude-haiku-5.5", "claude-sonnet-5.5", "claude-opus-5.5"])
        modellist.path_of(self.root).write_text("not json", encoding="utf-8")
        self.assertIsNone(modellist.load(self.root))
        modellist.path_of(self.root).write_text(json.dumps({"models": "x"}), encoding="utf-8")
        self.assertIsNone(modellist.load(self.root))

    def test_a_task_gets_its_pick_from_the_saved_list_and_mode_me_or_no_list_gets_none(self) -> None:
        self.start()
        picks = thinkfacts.live_picks(self.root, self.data())
        self.assertEqual((picks["worker"]["model"], picks["reviewer"]["model"]), ("claude-sonnet-5.5", "claude-opus-5.5"))
        modellist.path_of(self.root).unlink()
        self.assertIsNone(thinkfacts.live_picks(self.root, self.data()))
        self.start("me")
        self.assertIsNone(thinkfacts.live_picks(self.root, self.data()))


class WorkerCallTests(PickCase):
    def test_a_call_with_no_model_runs_on_the_pick_autorun_off(self) -> None:
        """2026-12-18 (three real runs of five on Copilot CLI): the agent's first worker call named no model and was refused once. Now the hook puts the pick in and Copilot runs the call on it
        (`modifiedArgs`, measured on Copilot CLI 1.0.128: the subagent ran on the model put in); the ledger keeps that model, as for a call that named it."""
        self.start()
        self.assertFalse(autorun.is_on(self.data()))
        out = self.call_tool(0)
        self.assertEqual(out, {"modifiedArgs": dict(hooks.WORKER, prompt=self.PROMPTS[0], model="claude-sonnet-5.5")}, "every argument the agent sent stays, the model is added")
        self.assertEqual([row["model"] for row in self.ledger() if row["event"] == "start"], ["claude-sonnet-5.5"])

    def test_another_model_is_refused_and_the_pick_goes_through(self) -> None:
        self.start()
        out = self.call_tool(0, model="claude-opus-5.5")
        self.assertEqual(self.reason(out), autorun.say("workers.deny.model", model="claude-opus-5.5", wanted="claude-sonnet-5.5", why=autorun.say("workers.pick.why.level")))
        self.assertEqual(self.call_tool(0, model="claude-sonnet-5.5"), {})
        self.assertEqual([row["model"] for row in self.ledger() if row["event"] == "start"], ["claude-sonnet-5.5"])

    def test_a_step_with_no_files_gets_the_worker_pick_and_haiku_is_refused(self) -> None:
        """1.9.7 (the person's real task: a plan of an older version, no `(files: ...)`; Sonnet was refused and the step ran on Haiku)."""
        self.start()
        out = self.call_tool(1, model="claude-haiku-5.5")
        self.assertEqual(self.reason(out), autorun.say("workers.deny.model", model="claude-haiku-5.5", wanted="claude-sonnet-5.5", why=autorun.say("workers.pick.why.level")))
        self.assertEqual(self.call_tool(1, model="claude-sonnet-5.5"), {})

    def test_a_step_that_names_a_lighter_model_gets_the_worker_floor(self) -> None:
        """1.9.7 (the person): no worker below Sonnet medium, also when the plan's step says `(model: claude-haiku-5.5)`."""
        self.start()
        out = self.call_tool(2, model="claude-haiku-5.5")
        self.assertEqual(self.reason(out), autorun.say("workers.deny.model", model="claude-haiku-5.5", wanted="claude-sonnet-5.5", why=autorun.say("workers.pick.why.level")))
        self.assertEqual(self.call_tool(2, model="claude-sonnet-5.5"), {})

    def test_where_the_saved_list_holds_models_of_the_api_key_the_pick_is_one_of_them(self) -> None:
        """1.10 (Copilot CLI way): the hook's pick and the board's are the same model. The list is made as the link makes it (`ahp.models_of`) and saved as the board saves it."""
        from core import ahp  # noqa: PLC0415
        self.start()
        raw = [dict(listed(name), policyState="enabled", _meta={"source": "byok" if "/" in name else "copilot"})
               for name in ("claude-haiku-5.5", "claude-sonnet-5.5", "claude-opus-5.5", "anthropic/claude-opus-5-5", "anthropic/claude-sonnet-5-5", "anthropic/claude-haiku-5-5")]
        modellist.save(self.root, ahp.models_of({"agents": [{"provider": ahp.LOCAL_PROVIDER, "models": raw}]}))
        picks = thinkfacts.live_picks(self.root, self.data())
        self.assertEqual((picks["worker"]["model"], picks["reviewer"]["model"]), ("anthropic/claude-sonnet-5-5", "anthropic/claude-opus-5-5"))
        self.assertEqual(self.call_tool(2, model="anthropic/claude-sonnet-5-5"), {})
        self.assertTrue(self.denied(self.call_tool(2, model="claude-sonnet-5.5")))

    def test_the_model_of_the_main_chat_does_not_cap_the_worker(self) -> None:
        self.start()
        picks = thinkfacts.live_picks(self.root, self.data())
        found = subpick.for_step(picks, {"text": "x", "files": ["DEV/a.sql"]}, thinkfacts.rules(self.root))
        self.assertEqual(found["model"], "claude-sonnet-5.5")  # the same whatever `facts["current"]` is: the pick is worked out for a new chat
        import inspect

        self.assertNotIn("current", inspect.getsource(thinkfacts.live_picks).split('"""', 2)[2])  # the pick looks at no chat

    def test_mode_me_or_no_saved_list_checks_nothing(self) -> None:
        self.start("me")
        self.assertEqual(self.call_tool(0), {})
        self.start()
        modellist.path_of(self.root).unlink()
        self.assertEqual(self.call_tool(1), {})


class ReviewerTests(PickCase):
    def test_the_reviewer_is_the_strong_model_whatever_the_level_and_the_workers(self) -> None:
        held = thinkfacts.rules(self.root)
        facts = thinkfacts.collect(self.root, {"kind": "dev"}, None, MODELS, 0.0, True, None, held, None)
        for level in thinklevel.LEVELS:
            picks = subpick.picks(level, facts, held, 1, None, None)
            self.assertEqual((picks["reviewer"]["model"], picks["reviewer"]["reason"]), ("claude-opus-5.5", "strong"), level)
        self.assertEqual(subpick.REVIEWER_TIER, "strong")
        light = thinkfacts.collect(self.root, {"kind": "dev"}, None, MODELS[:2], 0.0, True, None, held, None)
        self.assertEqual(subpick.picks(0, light, held, 1, None, None)["reviewer"]["model"], "claude-sonnet-5.5")  # no strong model listed: the flow model, as before

    def test_a_reviewer_called_with_autorun_off_runs_on_the_strong_model(self) -> None:
        self.start()
        data = self.data()
        filled: Dict[str, Any] = {}
        self.assertIsNone(autorun.reviewer_refusal(self.root, TASK, data, {}, filled))
        self.assertEqual(filled, {"model": "claude-opus-5.5"}, "no model named: the strong one is put in")
        self.assertIn("claude-opus-5.5", autorun.reviewer_refusal(self.root, TASK, data, {"model": "claude-haiku-5.5"}, {}))
        self.assertIsNone(autorun.reviewer_refusal(self.root, TASK, data, {"model": "claude-opus-5.5"}, {}))
        self.start("me")
        filled = {}
        self.assertIsNone(autorun.reviewer_refusal(self.root, TASK, self.data(), {"model": "claude-haiku-5.5"}, filled))  # the person's own models are not looked at
        self.assertIsNone(autorun.reviewer_refusal(self.root, TASK, self.data(), {}, filled))
        self.assertEqual(filled, {}, "and nothing is put in")

    def test_a_reviewer_call_with_no_model_gets_the_strong_model_from_the_hook(self) -> None:
        from modules.task import task as task_ops, taskreview

        self.start()
        with task_ops.locked(self.root, TASK) as data:
            data["review"] = {"n": 1, "rounds": [], "extra": 0, "waived": None}
        self.dev("notes.md", "v1\n")
        taskreview.start(self.root, TASK, whole=True)  # a check is open: a reviewer may be called
        given = {"agent_type": "reviewer", "prompt": "check the task"}
        self.assertEqual(self.hook(hooks.pre_tool(SESSION, "Agent", given)), {"modifiedArgs": dict(given, model="claude-opus-5.5")})
        out = self.hook(hooks.pre_tool(SESSION, "Agent", dict(given, model="claude-haiku-5.5")))
        self.assertTrue(self.denied(out), "a weaker model named is still refused")
        self.assertEqual(self.hook(hooks.pre_tool(SESSION, "Agent", dict(given, model="claude-opus-5.5"))), {})


class AgentFileTests(PickCase):
    def front(self, name: str) -> str:
        text = (REPO_ROOT / ".github" / "agents" / name).read_text(encoding="utf-8")
        return text.split("---", 2)[1]

    def test_the_worker_has_the_four_tool_aliases_and_no_more(self) -> None:
        tools = re.search(r"^tools: \[(.*)\]$", self.front("worker.agent.md"), re.M)
        self.assertEqual([item.strip(" '") for item in tools.group(1).split(",")], ["read", "search", "edit", "execute"])

    def test_the_reviewer_file_names_the_strong_model_first(self) -> None:
        line = re.search(r"^model: \[(.*)\]$", self.front("reviewer.agent.md"), re.M).group(1)
        self.assertTrue(line.startswith("'Claude Opus 5.5"))
        self.assertNotIn("Haiku", line)
