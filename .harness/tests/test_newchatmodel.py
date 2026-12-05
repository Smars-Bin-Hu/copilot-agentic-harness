"""1.9.6 (D14): a chat the board makes always has a model. One function (`thinkfacts.new_chat_model`) picks it for every place that makes a chat; a walk over the source finds every call of
`link.create` and fails when a new one is not on the list; each caller is driven and the plan it hands to the link carries a model; the window of a chat does not change at `/compact`."""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

import support  # noqa: F401 - HARNESS_VSCODE_CLI=off
from taskcase import TASK
from test_superdirect import DirectCase, DirectLink

from core import config
from modules.task import boardserve, chatsend, task as task_ops, thinkfacts

ENGINE = Path(support.__file__).resolve().parent.parent / "engine"


def listed(name: str, levels: Any = ("low", "medium", "high")) -> Dict[str, Any]:
    return {"id": name, "name": name, "thinking": {"levels": list(levels), "default": "medium", "labels": {}}, "context": {"sizes": [{"id": 200000}, {"id": 1000000}], "default": 200000}}


MODELS = [listed("claude-sonnet-5.5"), listed("claude-opus-5.5"), listed("claude-haiku-5.5", ("low", "medium"))]


class ModelLink(DirectLink):
    """The superdirect link, with a host that lists a Sonnet, an Opus and a Haiku, and a `create` that takes the page's cid."""

    def model_list(self) -> List[Dict[str, Any]]:
        return [dict(item) for item in MODELS]

    def create(self, plan: Dict[str, Any], text: str, attachments: Any = None, cid: str = "") -> Dict[str, Any]:  # type: ignore[override]
        return super().create(plan, text, attachments)

    def chat_of(self, task: str, name: str = "") -> Dict[str, Any]:
        return {"bound": False}


class ModelCase(DirectCase):
    def make_link(self) -> Any:
        self.vs = ModelLink(self.root)
        return self.vs

    def made_model(self) -> Optional[Dict[str, Any]]:
        self.assertTrue(self.vs.made, "no chat was made")
        return self.vs.made[-1]["plan"]["model"]


class CallerWalk(ModelCase):
    """Every call of `link.create` in the engine is a place that makes a chat for a task. A new one must be added here, and to the tests below."""

    EXPECTED = {("boardserve.py", "skill"), ("boardserve.py", "placed"), ("boardserve.py", "create"), ("superdirect.py", "send"), ("vslink.py", "_move_chat")}

    def test_every_caller_of_link_create_is_known(self) -> None:
        found = set()
        for path in sorted((ENGINE / "modules").rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for func in [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]:
                for call in [node for node in ast.walk(func) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "create"]:
                    owner = ast.unparse(call.func.value)
                    if "link" in owner or (path.name == "vslink.py" and owner == "self"):  # the link's own new chat (review round 1: the walk missed `self.create` in vslink.py)
                        found.add((path.name, func.name))
        self.assertEqual(found, self.EXPECTED)

    def test_the_move_to_a_new_chat_takes_its_model_from_the_one_function(self) -> None:
        """Review round 1 (1.9.6): `_move_chat` (the gate move, Q4, and the cold move, Q7) used `thinkfacts.pick`, which gives None in mode `me` for a task with no model of its own."""
        tree = ast.parse((ENGINE / "modules" / "task" / "vslink.py").read_text(encoding="utf-8"))
        move = next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == "_move_chat")
        called = {ast.unparse(node.func) for node in ast.walk(move) if isinstance(node, ast.Call)}
        self.assertIn("thinkfacts.new_chat_model", called)
        self.assertNotIn("thinkfacts.pick", called)

    def test_super_reply_to_a_task_with_no_chat_has_a_model_the_kind_default(self) -> None:
        self.vs.bound_ok = False
        self.assertTrue(self.post({"text": "hi"})["ok"])
        self.assertEqual(self.made_model()["id"], "claude-sonnet-5.5")
        self.assertEqual(self.made_model()["config"]["thinkingLevel"], "medium")
        self.assertEqual(self.made_model()["config"]["contextSize"], 200000)

    def test_go_on_in_a_new_chat_and_a_new_chat_wanted_have_a_model(self) -> None:
        self.assertEqual(self.post({"text": "a", "new_chat": True})["how"], "new-chat")
        self.assertEqual(self.made_model()["id"], "claude-sonnet-5.5")

    def test_a_reopen_has_a_model(self) -> None:
        with task_ops.locked(self.root, TASK) as data:
            data["status"] = "closed"
        self.assertEqual(self.post({"text": "again"})["how"], "reopened")
        self.assertEqual(self.made_model()["id"], "claude-sonnet-5.5")

    def test_a_pick_of_the_person_wins_and_an_empty_one_is_not_a_chat_with_no_model(self) -> None:
        self.post({"text": "a", "new_chat": True, "model": "claude-haiku-5.5"})
        self.assertEqual(self.made_model()["id"], "claude-haiku-5.5")
        self.post({"text": "b", "new_chat": True, "model": ""})
        self.assertEqual(self.made_model()["id"], "claude-sonnet-5.5")

    def test_a_qa_task_gets_haiku(self) -> None:
        with task_ops.locked(self.root, TASK) as data:
            data["kind"] = "qa"
        self.vs.bound_ok = False
        self.post({"text": "hi"})
        self.assertEqual(self.made_model()["id"], "claude-haiku-5.5")

    def test_the_tasks_own_model_comes_before_the_kind_default_in_me_mode(self) -> None:
        self.request("POST", "/api/language", {"models": "me"}, cookie=self.cookie)
        with task_ops.locked(self.root, TASK) as data:
            data["chat"] = {"model": {"id": "claude-opus-5.5"}}
        self.vs.bound_ok = False
        self.post({"text": "hi"})
        self.assertEqual(self.made_model()["id"], "claude-opus-5.5")
        with task_ops.locked(self.root, TASK) as data:
            data["chat"] = {}
        self.post({"text": "again", "new_chat": True})
        self.assertEqual(self.made_model()["id"], "claude-sonnet-5.5")  # mode me and nothing picked: the kind's default, not the host's

    def test_a_host_that_lists_no_model_of_the_kind_says_the_host_chooses(self) -> None:
        self.vs.model_list = lambda: [listed("some-other-model")]  # type: ignore[method-assign]
        self.vs.bound_ok = False
        found = self.post({"text": "hi"})
        self.assertEqual((found["ok"], found.get("model")), (True, "host"))
        self.assertIsNone(self.made_model())

    def test_the_one_click_skill_on_a_task_and_the_new_task_form_have_a_model(self) -> None:
        board = boardserve.Board.__new__(boardserve.Board)  # `click_model` and the plan of `create` only read the root and the link
        board.root, board.link = self.root, self.vs
        self.assertEqual(board.click_model({"task": TASK})["id"], "claude-sonnet-5.5")
        self.assertEqual(board.click_model({"task": TASK, "model": ""})["id"], "claude-sonnet-5.5")
        self.assertEqual(board.click_model({})["id"], "claude-sonnet-5.5")  # a short one-off chat: Fusion is not listed here, so the default of a task kind
        plan: Dict[str, Any] = {"kind": "qa", "model": None}
        self.request("POST", "/api/language", {"models": "me"}, cookie=self.cookie)
        thinkfacts.plan_new(self.root, self.vs, plan, 0)
        self.assertEqual(plan["model"]["id"], "claude-haiku-5.5")
        self.request("POST", "/api/language", {"models": "harness"}, cookie=self.cookie)
        plan = {"kind": "dev", "model": None}
        thinkfacts.plan_new(self.root, self.vs, plan, 0)
        self.assertEqual(plan["model"]["id"], "claude-sonnet-5.5")


class FunctionTests(ModelCase):
    def test_the_order_of_the_choices(self) -> None:
        found = {"kind": "dev"}
        self.assertEqual(thinkfacts.new_chat_model(self.root, self.vs, TASK, found, {"id": "x"}), ({"id": "x"}, None, "picked"))
        model, think, how = thinkfacts.new_chat_model(self.root, self.vs, TASK, found)
        self.assertEqual((model["id"], how, think["reason"]), ("claude-sonnet-5.5", "level", "default"))
        self.assertEqual(thinkfacts.new_chat_model(self.root, self.vs, TASK, {"kind": "qa"})[0]["id"], "claude-haiku-5.5")
        self.vs.model_list = lambda: []  # type: ignore[method-assign]
        self.assertEqual(thinkfacts.new_chat_model(self.root, self.vs, TASK, found)[0::2], (None, "none"))
        self.assertEqual(thinkfacts.new_chat_model(self.root, self.vs, TASK, {"kind": "dev", "chat": {"model": {"id": "mine"}}})[0::2], ({"id": "mine"}, "own"))


class WindowTests(DirectCase):
    def test_the_window_in_the_task_head_is_the_prompt_limit_and_holds_across_compact(self) -> None:
        from modules.task import chatctx

        limits = {"claude-sonnet-5.5": {"window": 1000000, "output": 128000, "size": 200000}}
        sized = {"id": "1", "message": {"model": {"id": "claude-sonnet-5.5", "config": {"contextSize": 200000}}}, "usage": {"model": "claude-sonnet-5.5", "inputTokens": 61000, "outputTokens": 300}}
        compact = {"id": "2", "message": {"text": "/compact"}, "usage": {"model": "claude-sonnet-5.5", "inputTokens": 59000, "outputTokens": 0}}
        before, after = chatctx.meter({"turns": [sized]}, limits), chatctx.meter({"turns": [sized, compact]}, limits)
        self.assertEqual((before["window"], after["window"]), (200000, 200000))
        self.assertEqual(chatctx.capacity("claude-sonnet-5.5", limits, chatctx.chosen_size({"turns": [sized, compact]}, "claude-sonnet-5.5")), 200000)


class FirstTurnCheckTests(ModelCase):
    """1.9.6 (D15): the model a message asked for against the one that ran it, for every chat."""

    @staticmethod
    def turn(wanted: str, ran: str, **more: Any) -> Dict[str, Any]:
        return {"id": "t", "message": {"text": "go", "model": {"id": wanted}} if wanted else {"text": "go"}, "usage": {"model": ran, "inputTokens": 5, "outputTokens": 1} if ran else None, **more}

    def test_a_model_that_was_asked_for_and_did_not_run_is_found(self) -> None:
        from modules.task import modelcheck

        self.assertEqual(modelcheck.asked({"turns": [self.turn("claude-sonnet-5.5", "claude-haiku-5.5")]}), {"wanted": "claude-sonnet-5.5", "ran": "claude-haiku-5.5"})
        self.assertIsNone(modelcheck.asked({"turns": [self.turn("claude-sonnet-5.5", "claude-sonnet-5.5-20261101")]}))  # a version tag is the same model
        self.assertIsNone(modelcheck.asked({"turns": [self.turn("auto", "gpt-6-luna")]}))  # Fusion is a router: it is never wrong
        self.assertIsNone(modelcheck.asked({"turns": [self.turn("", "gpt-6-luna")]}))  # a message that names no model asks for nothing
        self.assertIsNone(modelcheck.asked({"turns": [self.turn("claude-sonnet-5.5", "")]}))  # not run yet: not checked yet
        self.assertIsNone(modelcheck.asked({}))
        self.assertIsNone(modelcheck.asked({"turns": [self.turn("claude-sonnet-5.5", "claude-haiku-5.5"), self.turn("claude-sonnet-5.5", "claude-sonnet-5.5")]}))  # the newest says
        self.assertEqual(modelcheck.asked({"turns": [self.turn("claude-sonnet-5.5", "claude-haiku-5.5"), self.turn("", "claude-haiku-5.5")]})["ran"], "claude-haiku-5.5")  # a later turn that asked for nothing does not clear it

    def test_the_start_order_uses_the_same_check(self) -> None:
        from modules.task import autorun_start, modelcheck

        self.assertIs(autorun_start.differs, modelcheck.differs)
        self.assertTrue(modelcheck.differs("claude-haiku-5.5", "gpt-6-luna"))
        self.assertFalse(modelcheck.differs("auto", "gpt-6-luna"))
        self.assertFalse(modelcheck.differs("", "gpt-6-luna"))

    def test_the_chat_the_page_reads_carries_the_two_names(self) -> None:
        import inspect

        from modules.task import vslink

        self.assertIn('out["model_ask"] = modelcheck.asked(cached["state"])', inspect.getsource(vslink.VsLink.chat_of))
        desk = (ENGINE / "modules" / "task" / "web" / "desk.js").read_text(encoding="utf-8")
        self.assertIn('t("desk.warn.model", {wanted: name(ask.wanted), ran: name(ask.ran)})', desk)
        self.assertIn("askedLine()]", desk.split("function warnLines()", 1)[1].split("function warnHover", 1)[0])  # in the hover of the head's warning, beside the other lines


class DefaultTests(ModelCase):
    def test_a_plan_with_no_fusion_tier_does_not_list_fusion(self) -> None:
        from core import ahp

        def host(tiers: Any) -> Dict[str, Any]:
            meta = {"vscode.chat.autoTiers": {"tiers": tiers}} if tiers is not None else {}
            return {"agents": [{"provider": ahp.LOCAL_PROVIDER, "models": [{"id": "auto", "name": "Copilot Fusion", "_meta": meta, "configSchema": {"properties": {"tier": {"enum": ["balance"], "default": "balance"}}}},
                                                                            {"id": "claude-haiku-5.5", "policyState": "enabled"}]}]}

        ids = lambda state: [item["id"] for item in ahp.models_of(state)]  # noqa: E731
        self.assertEqual(ids(host([{"id": "balance", "enabled": True}, {"id": "hydrafusion", "enabled": False}])), ["auto", "claude-haiku-5.5"])
        self.assertEqual(ids(host([{"id": "balance", "enabled": False}, {"id": "hydrafusion", "enabled": False}])), ["claude-haiku-5.5"])
        self.assertEqual(ids(host(None)), ["auto", "claude-haiku-5.5"])  # the host does not say: as before
        self.assertEqual(ids(host([])), ["auto", "claude-haiku-5.5"])

    def test_the_new_task_dialog_is_given_the_default_of_each_kind(self) -> None:
        board = boardserve.Board.__new__(boardserve.Board)
        board.root, board.link = self.root, self.vs
        found = board.kind_defaults()
        self.assertEqual((found["dev"], found["qa"], found["design"]), ("claude-sonnet-5.5", "claude-haiku-5.5", "claude-sonnet-5.5"))
        self.vs.model_list = lambda: []  # type: ignore[method-assign]
        self.assertEqual(board.kind_defaults(), {})  # nothing listed: nothing is guessed
