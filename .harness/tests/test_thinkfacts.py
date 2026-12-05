"""The thinking level on the board (1.9): the level is kept on the task, every message the board sends names the model the level decides, an approval can carry the person's words and a level,
the New task form starts on the level's model, the person can take the choice back (`models: me`), and each message leaves what was decided in `.task/sent.jsonl`."""

from __future__ import annotations

import json
from typing import Any, Dict, List

import support  # noqa: F401 - HARNESS_VSCODE_CLI=off
from taskcase import SESSION, TASK
from test_chatsend import SendCase
from test_vslink import chat_state, until

from core import config, tasks
from modules.task import chatsend, taskboard, thinkfacts, thinklevel


def listed(name: str, levels: Any = ("low", "medium", "high"), sizes: Any = (200000, 1000000)) -> Dict[str, Any]:
    """A model as the host lists it."""
    return {"id": name, "name": name.title(), "policyState": "enabled", "maxContextWindow": 1000000, "_meta": {"priceCategory": "medium"},
            "configSchema": {"properties": {"thinkingLevel": {"enum": list(levels), "default": "medium"}, "contextSize": {"enum": list(sizes), "default": sizes[0]}}}}


SONNET, OPUS = "claude-sonnet-5.5", "claude-opus-5.5"
MODELS = {"agents": [{"provider": "copilotcli", "models": [listed(SONNET), listed(OPUS), listed("claude-haiku-5.5", ("low", "medium"))]}]}


def usage(model: str, at: str, expires: str) -> str:
    """One model call of the main agent in Copilot's record, with what it was billed."""
    details = [{"tokenType": kind, "tokenCount": 10, "costPerBatch": cost, "batchSize": 1000000} for kind, cost in (("cache_read", 11e9), ("cache_write", 260e9), ("output", 510e9))]
    return json.dumps({"type": "session.usage_record", "timestamp": at, "data": {"usage": {"model": model, "interactionType": "conversation-agent", "cacheExpiresAt": expires, "copilotUsage": {"tokenDetails": details}}}})


class ThinkCase(SendCase):
    """The board with a host that lists a default model, a stronger one and a light one."""

    def make_link(self) -> Any:
        link = super().make_link()
        self.state = chat_state(SESSION, model=SONNET)  # the chat last ran on the default model; nothing says whether its cache is warm
        for turn in self.state.get("turns") or []:  # a short chat (its fixed start and a little more): a new thinking level is cheap on it
            turn["usage"].update(inputTokens=60000, outputTokens=100)
        self.host.answers["subscribe"] = lambda params: {"snapshot": {"state": MODELS if params["channel"] == "ahp-root:/" else self.state}}
        return link

    def sent_rows(self) -> List[Dict[str, Any]]:
        return [json.loads(line) for line in chatsend.sent_file(self.root, TASK).read_text(encoding="utf-8").splitlines()]

    def set_level(self, level: Any, **more: Any) -> Any:
        return self.post("/api/think", {"step": "set", "level": level, **more})


class LevelTests(ThinkCase):
    def test_the_slider_reads_every_level_and_keeps_the_one_set(self) -> None:
        status, data, _ = self.post("/api/think", {"step": "read"})
        self.assertEqual(status, 200, data)
        seen = data["result"]
        self.assertEqual((seen["mode"], seen["level"], seen["max_level"], seen["max_reason"], [item["level"] for item in seen["levels"]]), ("harness", 0, 3, "", [0, 1, 2, 3]))
        self.assertEqual(seen["levels"][0]["model"], {"id": SONNET, "name": "Claude-Sonnet-5.5"})  # the id for the logic, the host's name to draw
        self.assertEqual(seen["levels"][0]["effort"], {"id": "medium", "name": "medium"})
        self.assertIsInstance(seen["levels"][3]["multiplier"], float)  # a plain number: the page formats it
        self.assertTrue(all(item["reason"] in thinklevel.REASONS for item in seen["levels"]))
        status, data, _ = self.set_level(2)
        self.assertEqual((status, data["result"]["level"]), (200, 2))
        self.assertEqual(self.data()["think"]["level"], 2)
        self.assertIn("think-level", [item["what"] for item in self.data()["events"]])
        events = len(self.data()["events"])
        self.set_level(2)
        self.assertEqual(len(self.data()["events"]), events)  # the same level again is no change
        for bad in (4, -1, "2", None, True, 1.5):
            self.assertEqual(self.set_level(bad)[0], 409, bad)
        self.assertEqual(self.data()["think"]["level"], 2)
        self.assertEqual(self.post("/api/think", {"step": "other"})[0], 409)
        self.assertEqual(self.post("/api/think", {"step": "read"}, cookie="")[0], 403)  # the paired browser only

    def test_the_new_task_form_asks_with_a_kind_and_no_task(self) -> None:
        status, data, _ = self.request("POST", "/api/think", {"kind": "qa", "step": "read"}, cookie=self.cookie)
        self.assertEqual(status, 200, data)
        self.assertEqual((data["result"]["fresh"], data["result"]["levels"][0]["model"]["id"], data["result"]["levels"][0]["context"]), (True, "claude-haiku-5.5", 200000))  # a Q&A task starts light
        self.assertEqual(data["result"]["levels"][2]["reason"], "fresh_chat")
        self.assertEqual(self.request("POST", "/api/think", {"kind": "nothing", "step": "read"}, cookie=self.cookie)[0], 409)
        self.assertEqual(self.request("POST", "/api/think", {"kind": "dev", "step": "set", "level": 1}, cookie=self.cookie)[0], 409)  # nothing to keep it on

    def test_a_row_of_the_board_carries_the_level_and_the_mark(self) -> None:
        self.set_level(3)
        rows = self.request("POST", "/api/board", {})[1]["rows"]
        row = next(item for item in rows if item["name"] == "job1")
        self.assertEqual((row["think"]["mode"], row["think"]["level"], row["think"]["max_level"], row["think"]["max_reason"]), ("harness", 3, 3, ""))
        self.assertGreater(row["think"]["multiplier"], 2.0)  # the stronger model and longer answers


class SendTests(ThinkCase):
    def go(self, **more: Any) -> Dict[str, Any]:
        self.go_mark()
        status, data, _ = self.post("/api/send", {"kind": "go", "step": "act", **more})
        self.assertEqual(status, 200, data)
        return self.sent_rows()[-1]

    def test_off_sends_the_default_model_of_the_kind(self) -> None:
        row = self.go()
        self.assertEqual(row["model"]["id"], SONNET)
        self.assertEqual(row["model"]["config"]["thinkingLevel"], "medium")
        self.assertEqual((row["think"]["level"], row["think"]["model"], row["think"]["effort"]), (0, SONNET, "medium"))

    def test_deep_raises_thinking_on_the_same_model(self) -> None:
        self.set_level(1)
        row = self.go()
        self.assertEqual((row["model"]["id"], row["model"]["config"]["thinkingLevel"], row["think"]["level"]), (SONNET, "high", 1))

    def test_max_sends_the_stronger_model_with_longer_thinking(self) -> None:
        self.set_level(3)
        row = self.go()
        self.assertEqual((row["model"]["id"], row["model"]["config"]["thinkingLevel"], row["think"]["level"]), (OPUS, "high", 3))
        self.assertEqual(row["think"]["reason"], "switch_now")  # the chat ran on the default model and nothing says its cache is cold

    def test_the_person_picks_models_then_the_task_model_goes_as_before(self) -> None:
        self.assertEqual(self.post("/api/setting", {"id": "claude-haiku-5.5", "thinking": "low"})[0], 200)
        self.set_level(3)
        status, data, _ = self.request("POST", "/api/language", {"models": "me"}, cookie=self.cookie)
        self.assertEqual((status, data.get("result", data).get("models")), (200, "me"), data)
        self.assertEqual(thinkfacts.mode(self.root), "me")
        row = self.go()
        self.assertEqual(row["model"], {"id": "claude-haiku-5.5", "config": {"thinkingLevel": "low"}})
        self.assertNotIn("think", row)  # no decision was made
        self.assertEqual(self.post("/api/think", {"step": "read"})[1]["result"]["mode"], "me")
        self.assertEqual(self.request("POST", "/api/language", {"models": "robot"}, cookie=self.cookie)[0], 409)
        self.assertEqual(self.request("POST", "/api/language", {"models": "harness"}, cookie=self.cookie)[0], 200)
        self.assertEqual(thinkfacts.mode(self.root), "harness")
        self.assertEqual(config.policy_or_empty(self.root, "user").get("language"), "en")  # the language beside it was not touched

    def test_a_host_with_no_model_of_the_tier_keeps_the_task_model(self) -> None:
        with self.vs.lock:
            self.vs.models = [item for item in self.vs.models if "haiku" in item["id"]]  # as if the host listed no Sonnet and no Opus
        self.assertEqual(self.post("/api/setting", {"id": "claude-haiku-5.5", "thinking": "low"})[0], 200)
        self.set_level(2)
        row = self.go()
        self.assertEqual(row["model"], {"id": "claude-haiku-5.5", "config": {"thinkingLevel": "low"}})  # the harness cannot say which model is the default here
        self.assertEqual((row["think"]["level"], row["think"]["reason"]), (2, "no_models"))


class CapTests(ThinkCase):
    """Settings > Preference, Models: Harness: the highest level a task may use."""

    go = SendTests.go

    def test_the_cap_holds_for_the_slider_and_the_message(self) -> None:
        self.assertEqual(self.post("/api/think", {"step": "cap"})[1]["result"], {"cap": None})
        self.set_level(3)
        status, data, _ = self.post("/api/think", {"step": "cap", "cap": 1})
        self.assertEqual((status, data.get("result")), (200, {"cap": 1}), data)
        self.assertEqual(config.policy_or_empty(self.root, "user").get("think_max"), 1)
        seen = self.post("/api/think", {"step": "read"})[1]["result"]
        self.assertEqual((seen["level"], seen["set_level"], seen["max_level"], seen["max_reason"]), (1, 3, 1, "capped"))  # the task keeps 3: lifting the cap brings it back
        row = self.go()
        self.assertEqual((row["model"]["id"], row["think"]["level"]), (SONNET, 1))
        for bad in (4, -1, "2", True, 1.5):
            self.assertEqual(self.post("/api/think", {"step": "cap", "cap": bad})[0], 409)
        self.assertEqual(config.policy_or_empty(self.root, "user").get("think_max"), 1)  # nothing written
        self.assertEqual(self.post("/api/think", {"step": "cap", "cap": None})[1]["result"], {"cap": None})
        self.assertIsNone(config.policy_or_empty(self.root, "user").get("think_max"))  # the override has no key: the shipped null holds
        self.assertEqual(self.post("/api/think", {"step": "read"})[1]["result"]["max_level"], 3)


class RelayTests(ThinkCase):
    """1.9: the message autorun sends after each turn follows the level too, and leaves its decision in `.task/sent.jsonl`."""

    def relay(self, chat_model: Any = None) -> Any:
        data = tasks.read(self.root, TASK)
        return self.vs._relay_model(TASK, data, chat_model if chat_model is not None else {"id": SONNET})

    def test_the_relay_names_the_model_of_the_level(self) -> None:
        self.set_level(3)
        model, think = self.relay()
        self.assertEqual((model["id"], model["config"]["thinkingLevel"], think["level"], think["model"]), (OPUS, "high", 3, OPUS))
        self.set_level(0)
        model, think = self.relay()
        self.assertEqual((model["id"], think["level"]), (SONNET, 0))

    def test_the_person_picks_models_then_the_relay_keeps_the_chat_model(self) -> None:
        self.set_level(3)
        self.assertEqual(self.request("POST", "/api/language", {"models": "me"}, cookie=self.cookie)[0], 200)
        self.assertEqual(self.relay({"id": "chat-own"}), ({"id": "chat-own"}, None))

    def test_a_failure_keeps_the_chat_model(self) -> None:
        original = thinkfacts.pick
        thinkfacts.pick = lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("x"))  # type: ignore[assignment]
        self.addCleanup(setattr, thinkfacts, "pick", original)
        self.assertEqual(self.relay({"id": "chat-own"}), ({"id": "chat-own"}, None))

    def test_a_relay_that_went_is_in_the_trace(self) -> None:
        self.set_level(1)
        model, think = self.relay()
        self.vs._relay_sent(TASK, "go on", model, think)
        row = self.sent_rows()[-1]
        self.assertEqual((row["kind"], row["by"], row["text"], row["think"]["level"]), ("relay", "autorun", "go on", 1))
        self.assertEqual(thinkfacts.sent_thinks(self.root, TASK)[-1][1]["level"], 1)

    def test_the_facts_say_whether_autorun_runs(self) -> None:
        data = tasks.read(self.root, TASK)
        self.assertFalse(thinkfacts.collect_live(self.root, self.vs, TASK, data)["autorun"])
        self.assertTrue(thinkfacts.collect_live(self.root, self.vs, TASK, dict(data, autorun={"state": "on"}))["autorun"])


class ApprovalTests(ThinkCase):
    def test_an_approval_carries_the_words_and_the_level(self) -> None:
        from test_chatsend import confirm_requirement
        from core import tasks

        confirm_requirement(self.root, TASK)
        code = tasks.plan_digest(self.root, TASK)[:6]
        status, data, _ = self.post("/api/act", {"action": "approve-plan", "step": "act", "code": code, "words": "keep the old rounding behind a flag", "think": 1})
        self.assertEqual(status, 200, data)
        self.assertEqual(data["result"]["agent"], "sending")
        self.assertTrue(until(lambda: chatsend.sent_file(self.root, TASK).exists() and bool(self.sent_rows())), "the go-on was not sent")  # the file is made before its line is written
        row = self.sent_rows()[-1]
        self.assertIn("keep the old rounding behind a flag", row["text"])
        self.assertTrue(row["text"].startswith("Plan approved"))
        self.assertEqual(self.data()["think"]["level"], 1)
        self.assertEqual((row["model"]["id"], row["model"]["config"]["thinkingLevel"]), (SONNET, "high"))

    def test_words_and_a_level_that_are_wrong_stop_the_approval(self) -> None:
        from test_chatsend import confirm_requirement
        from core import tasks

        confirm_requirement(self.root, TASK)
        code = tasks.plan_digest(self.root, TASK)[:6]
        for bad in ({"words": "x" * (chatsend.MAX_NOTE + 1)}, {"think": 7}, {"think": "1"}):
            self.assertEqual(self.post("/api/act", {"action": "approve-plan", "step": "act", "code": code, **bad})[0], 409, bad)
        self.assertFalse(tasks.plan_approved(self.root, TASK, self.data()))  # nothing was approved

    def test_an_approval_that_does_not_wake_the_agent_keeps_neither(self) -> None:
        from test_chatsend import confirm_requirement
        from core import tasks

        confirm_requirement(self.root, TASK)
        code = tasks.plan_digest(self.root, TASK)[:6]
        status, data, _ = self.post("/api/act", {"action": "approve-plan", "step": "act", "code": code, "no_wake": True, "words": "not sent", "think": 3})
        self.assertEqual(status, 200, data)
        self.assertEqual(data["result"]["agent"], "none")
        self.assertNotIn("think", self.data())
        self.assertFalse(chatsend.sent_file(self.root, TASK).exists())


class FactsTests(ThinkCase):
    def test_the_record_of_the_session_says_whether_the_cache_is_warm(self) -> None:
        path = self.root / "events.jsonl"
        path.write_text("not json\n" + usage(SONNET, "2026-11-30T10:00:00.000Z", "2026-11-30T10:05:00.000Z") + "\n", encoding="utf-8")
        seen = thinkfacts.record(path)
        self.assertEqual((seen["model"], seen["prices"][SONNET]), (SONNET, {"read": 11.0, "write": 260.0, "output": 510.0}))  # credits per million, as billed
        held = thinkfacts.rules(self.root)
        at = seen["at"]
        self.assertEqual(thinkfacts.cache_of({"state": "idle"}, seen, at + 60, held, SONNET), "warm")
        self.assertEqual(thinkfacts.cache_of({"state": "idle"}, seen, at + 280, held, SONNET), "cold")  # inside the margin before the end
        self.assertEqual(thinkfacts.cache_of({"state": "busy"}, None, at + 9999, held, SONNET), "warm")  # a chat that works is warm
        self.assertIsNone(thinkfacts.cache_of({"state": "idle"}, None, at, held, SONNET))
        self.assertEqual(thinkfacts.cache_of({"state": "idle"}, dict(seen, expires=None), at + 200, held, SONNET), "warm")  # no time in the record: the rules' life of the model
        self.assertEqual(thinkfacts.cache_of({"state": "idle"}, dict(seen, expires=None), at + 400, held, SONNET), "cold")
        self.assertIsNone(thinkfacts.record(self.root / "missing.jsonl"))

    def test_the_facts_of_a_chat_that_ran_decide_smart_by_the_cache(self) -> None:
        held = thinkfacts.rules(self.root)
        models = self.vs.model_list()
        view = {"bound": True, "state": "idle", "model": SONNET, "context": {"used": 200000}}
        seen = {"at": 1000.0, "expires": 1300.0, "model": SONNET, "prices": {}}
        warm = thinkfacts.collect(self.root, {"kind": "dev"}, view, models, 1100.0, False, None, held, seen)
        cold = thinkfacts.collect(self.root, {"kind": "dev"}, view, models, 1400.0, False, None, held, seen)
        self.assertEqual((warm["cache"], warm["history"], warm["current"], warm["fresh"]), ("warm", 200000, SONNET, False))
        self.assertIsNone(warm["window"])  # the host gave no size of the window: none is made up
        sized = thinkfacts.collect(self.root, {"kind": "dev"}, dict(view, context={"used": 200000, "window": 1000000, "percent": 20}), models, 1100.0, False, None, held, seen)
        line = thinkfacts.entry_of(thinklevel.decide(2, sized, held), sized)
        self.assertEqual((sized["window"], line["window"], line["history"]), (1000000, 1000000, 200000))
        self.assertEqual(line["avoided_credits"], thinklevel.decide(2, sized, held)["avoided_credits"])
        self.assertGreater(line["avoided_credits"], 0)  # the change of model that waits: what writing 200k again on the stronger model would have cost
        near = thinkfacts.think_near([(1100.0, line)], 1101.0)
        self.assertEqual((near["window"], near["avoided_credits"]), (1000000, line["avoided_credits"]))
        self.assertEqual((thinklevel.decide(2, warm, held)["reason"], thinklevel.decide(2, warm, held)["model"]["id"]), ("cache_warm_wait", SONNET))
        self.assertEqual((thinklevel.decide(2, cold, held)["reason"], thinklevel.decide(2, cold, held)["model"]["id"]), ("cache_cold", OPUS))
        unbound = thinkfacts.collect(self.root, {"kind": "dev"}, {"bound": False}, models, 1100.0, False, None, held, seen)
        self.assertEqual((unbound["fresh"], thinklevel.decide(2, unbound, held)["reason"]), (True, "fresh_chat"))

    def test_a_broken_policy_part_leaves_the_defaults(self) -> None:
        (self.root / ".harness" / "policies" / "task.override.json").write_text(json.dumps({"think": {"switch_tokens": 1000, "tiers": "all", "effort": True, "unknown": 1}}), encoding="utf-8")
        held = thinkfacts.rules(self.root)
        self.assertEqual((held["switch_tokens"], held["tiers"], held["effort"]), (1000, thinklevel.DEFAULTS["tiers"], thinklevel.DEFAULTS["effort"]))
        self.assertNotIn("unknown", held)


class WindowFactsTests(ThinkCase):
    def record_file(self, session: str, lines: List[str]) -> None:
        folder = self.root / "copilot-home" / "session-state" / session
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "events.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def with_records(self, lines: List[str]) -> Any:
        from unittest import mock
        from core import copilot_events

        self.record_file("s-big", lines)
        with __import__("modules.task.task", fromlist=["locked"]).locked(self.root, TASK) as data:
            data.setdefault("sessions", []).append({"session_id": "s-big", "surface": "vscode", "at": "2026-11-30T09:00:00+00:00"})
        return mock.patch.object(copilot_events, "home", lambda: self.root / "copilot-home")

    def test_the_cache_is_read_from_the_chat_the_board_is_bound_to(self) -> None:
        """Real host, 2026-12-01: the board moved a task to a new chat; the task still named the old chat, whose cache had run out, so the warm new chat was taken as cold."""
        import datetime
        from unittest import mock

        def stamp(seconds: float) -> str:
            return (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%S.000Z")

        self.record_file("s-new", [usage(SONNET, stamp(-20), stamp(280))])
        with self.with_records([usage(SONNET, stamp(-900), stamp(-600))]), mock.patch.object(self.vs, "sdk_ids", lambda task: ["s-gone", "s-new"]):
            self.assertEqual(self.post("/api/think", {"step": "read"})[1]["result"]["cache"], "warm")
            self.assertEqual(thinkfacts.session_path(self.data(), ["s-gone", "s-new"]).parent.name, "s-new")
        with self.with_records([usage(SONNET, stamp(-900), stamp(-600))]):
            self.assertEqual(self.post("/api/think", {"step": "read"})[1]["result"]["cache"], "cold")  # without the link's ids: the task's own newest session, as before

    def test_the_first_call_of_the_newest_chat_is_what_a_new_chat_reads_back(self) -> None:
        first = json.dumps({"type": "session.usage_record", "timestamp": "2026-11-30T10:00:00.000Z", "data": {"usage": {"model": SONNET, "interactionType": "conversation-agent", "inputTokens": 140000}}})
        with self.with_records(["bad line", first]):
            held = thinkfacts.rules(self.root)
            self.assertEqual(thinkfacts.reread(self.root, dict(self.data(), task=TASK), held), 140000)
            seen = self.post("/api/think", {"step": "read"})[1]["result"]
        self.assertEqual(seen["reread"], 140000)
        self.assertEqual(thinkfacts.reread(self.root, {"task": TASK}, held), held["fresh_tokens"] + sum((self.root / TASK / name).stat().st_size for name in thinkfacts.STATE_FILES if (self.root / TASK / name).exists()) // 4)

    def test_the_fixed_start_is_what_this_chat_measured_else_the_default_of_its_kind(self) -> None:
        """1.9.6 (Q13): every line is this chat's own F plus a line on the message part."""
        held = thinkfacts.rules(self.root)
        thinkfacts._heads.clear()
        self.assertEqual(thinkfacts.head_of(self.root, None, held), 58000, "a main chat that measured none: step 0's 52-61k")
        self.assertEqual([thinkfacts.head_of(self.root, None, held, kind) for kind in ("taskmain", "worker", "reviewer")], [31000, 40000, 7500])
        first = json.dumps({"type": "session.usage_record", "timestamp": "2026-11-30T10:00:00.000Z", "data": {"usage": {"model": SONNET, "interactionType": "conversation-agent", "inputTokens": 52300}}})
        with self.with_records([first]):
            self.assertEqual(thinkfacts.head_of(self.root, dict(self.data(), task=TASK), held), 52300)  # its own first call
            self.assertEqual(thinkfacts.head_of(self.root, dict(self.data(), task=TASK), held, "worker"), 40000, "another kind: its default, not this chat's")
        thinkfacts._heads.clear()
        silly = json.dumps({"type": "session.usage_record", "timestamp": "2026-11-30T10:00:00.000Z", "data": {"usage": {"model": SONNET, "interactionType": "conversation-agent", "inputTokens": 900}}})
        with self.with_records([silly]):
            self.assertEqual(thinkfacts.head_of(self.root, dict(self.data(), task=TASK), held), 58000, "a first call that is no fixed start (900 tokens): the default")
        thinkfacts._heads.clear()

    def test_only_the_compactions_copilot_made_in_this_stage_count(self) -> None:
        def start(at: str, **data: Any) -> str:
            return json.dumps({"type": "session.compaction_start", "timestamp": at, "data": data})

        def done(at: str) -> str:
            return json.dumps({"type": "session.compaction_complete", "timestamp": at, "data": {"success": True, "preCompactionTokens": 190000, "postCompactionTokens": 40000}})

        user = json.dumps({"type": "user.message", "timestamp": "2026-11-30T10:00:00.000Z", "data": {"content": "go"}})
        turn = json.dumps({"type": "assistant.turn_start", "timestamp": "2026-11-30T10:00:01.000Z", "data": {}})
        lines = [user, turn,
                 start("2026-11-30T10:10:00.000Z", trigger="threshold"), done("2026-11-30T10:10:05.000Z"),
                 start("2026-11-30T10:20:00.000Z", trigger="manual"), done("2026-11-30T10:20:05.000Z"),
                 user.replace("10:00:00", "10:25:00"), turn.replace("10:00:01", "10:25:01"),  # the person's next message after the /compact
                 start("2026-11-30T10:30:00.000Z", trigger="threshold"), done("2026-11-30T10:30:05.000Z")]
        with self.with_records(lines):
            found = dict(self.data(), task=TASK, events=[], created_at="2026-11-30T09:00:00+00:00")
            self.assertEqual(thinkfacts.forced_compactions(found), 2)  # the one the person asked for is not counted
            found["events"] = [{"what": "approve-plan", "at": "2026-11-30T10:15:00+00:00"}]
            self.assertEqual(thinkfacts.forced_compactions(found), 1)  # a gate starts the count again
        self.assertIsNone(thinkfacts.forced_compactions({"sessions": [{"session_id": "nowhere"}]}))


class TraceTests(ThinkCase):
    def test_each_prompt_of_the_report_finds_the_level_it_was_sent_with(self) -> None:
        thinks = [(100.0, {"level": 0, "reason": "default", "model": SONNET, "effort": "medium", "multiplier": 1.0, "cache": "warm"}),
                  (500.0, {"level": 2, "reason": "cache_cold", "model": OPUS, "effort": "medium", "multiplier": 2.0, "cache": "cold"})]
        self.assertEqual(thinkfacts.think_near(thinks, 104.0)["level"], 0)
        self.assertEqual({key: value for key, value in thinkfacts.think_near(thinks, 530.0).items() if value is not None},
                         {"level": 2, "reason": "cache_cold", "model": OPUS, "effort": "medium", "multiplier": 2.0, "cache": "cold"})
        self.assertIsNone(thinkfacts.think_near(thinks, 300.0))  # typed in the editor: the board sent nothing near it
        self.assertIsNone(thinkfacts.think_near(thinks, None))
        prompts = [{"aiu": 10.0, "think": {"level": 2, "multiplier": 2.0}}, {"aiu": 4.0, "think": {"level": 0, "multiplier": 1.0}}, {"aiu": 3.0, "think": None}, {"aiu": None, "think": {"level": 3, "multiplier": 2.7}}]
        self.assertEqual(thinkfacts.extra_credits(prompts), 5.0)  # half of the 10 credits would not have been spent at the default
        self.assertIsNone(thinkfacts.extra_credits(prompts[1:3]))

    def test_what_ran_is_checked_against_what_the_board_asked_for(self) -> None:
        asked = {"model": SONNET, "effort": "Medium"}
        run = lambda model, effort="medium": {"model": model, "effort": effort, "calls": 2}  # noqa: E731
        self.assertEqual(thinkfacts.ran_check(asked, [run(SONNET)]), "same")
        self.assertEqual(thinkfacts.ran_check(asked, [run(SONNET), run(SONNET, "")]), "same")  # an effort the record does not give is not a difference
        self.assertEqual(thinkfacts.ran_check(asked, [run(SONNET), run(OPUS)]), "differs")
        self.assertEqual(thinkfacts.ran_check(asked, [run(SONNET, "high")]), "differs")
        for nothing in (None, {}, {"model": ""}):  # nothing asked: no verdict, not "same"
            self.assertIsNone(thinkfacts.ran_check(nothing, [run(SONNET)]))
        self.assertIsNone(thinkfacts.ran_check(asked, []))  # no run in the record: nothing to compare
        self.assertIsNone(thinkfacts.ran_check(asked, "not a list"))

    def test_the_routing_over_a_task_is_counted_with_the_failures(self) -> None:
        place = lambda chat, reason="x": {"chat": chat, "reason": reason}  # noqa: E731
        thinks = [(1.0, {"reason": "default", "place": None}), (2.0, {"reason": "cache_warm_wait", "place": place("compact")}), (3.0, {"reason": "fresh_chat", "place": place("new")}),
                  (4.0, {"reason": "switch_now", "switch_credits": 0.6, "place": place("keep")}), (5.0, {"reason": "failed", "place": None}), (6.0, {"reason": "default", "place": place("keep", "failed")})]
        prompts = [{"think": {"check": "differs"}}, {"think": {"check": "same"}}, {"think": None}]
        self.assertEqual(thinkfacts.routing_summary(thinks, prompts),
                         {"decisions": 6, "by_reason": {"default": 2, "cache_warm_wait": 1, "fresh_chat": 1, "switch_now": 1, "failed": 1}, "compactions": 1, "new_chats": 1, "switches": 1, "failed": 2, "differs": 1, "saved": None, "paid": None})
        self.assertIsNone(thinkfacts.routing_summary([], prompts))
        figures = [{"think": {"saved": 4.5}}, {"think": {"saved": -1.25}}, {"think": {"saved": None}}, {"think": {"saved": 0.75}}, {"think": None}]
        found = thinkfacts.routing_summary(thinks, figures)
        self.assertEqual((found["saved"], found["paid"]), (5.25, 1.25))  # what was saved and what was paid stay apart: one does not hide the other

    def test_what_a_decision_saved_is_worked_out_from_the_record_and_nothing_is_guessed(self) -> None:
        prices = {SONNET: {"read": 0.3, "write": 3.75, "output": 15.0}, OPUS: {"read": 0.5, "write": 6.25, "output": 25.0}}
        price = prices.get
        call = lambda at, size, model=SONNET, write=0: {"at": at, "model": model, "input": size, "read": size - write, "write": write}  # noqa: E731
        done = lambda at, before, after, ok=True, aiu=0.4: {"at": at, "ok": ok, "before": before, "after": after, "aiu": aiu}  # noqa: E731
        ask = lambda chat, **more: dict({"reason": "default", "history": 200000, "place": {"chat": chat, "reason": "x"}}, **more)  # noqa: E731
        # summed up first: 200k became 20k, then 10 calls read the smaller chat; the first wrote 8k, 1k of it the new message (written in both worlds)
        prompts = [{"session_id": "a", "at": 80.0, "compact": True, "compactions": [done(95.0, 200000, 20000)], "cache_calls": []},
                   {"session_id": "a", "at": 100.0, "compactions": [], "cache_calls": [call(101.0 + n, 21000, write=8000 if n == 0 else 0) for n in range(6)]},
                   {"session_id": "a", "at": 300.0, "compactions": [], "cache_calls": [call(301.0 + n, 30000) for n in range(4)]}]
        saved, how = thinkfacts.saved_of(ask("compact"), prompts, 1, price)
        cost = 0.4 + 7000 * (3.75 - 0.3) / 1e6  # Copilot's own figure for the summing up, and the 7k of the old chat the next call wrote where it would have read
        self.assertEqual(how, {"kind": "compact", "before": 200000, "after": 20000, "calls": 10, "cost": round(cost, 2)})
        self.assertEqual(saved, round(180000 * 0.3 * 10 / 1e6 - cost, 2))
        prompts[2]["compactions"] = [done(302.5, 90000, 9000)]  # Copilot summed the chat up again: the calls after it are not counted for the first
        self.assertEqual(thinkfacts.saved_of(ask("compact"), prompts, 1, price)[1]["calls"], 8)
        self.assertEqual(thinkfacts.saved_of(ask("compact"), prompts, 2, price), (None, None))  # no summing up just before this message, and one that came inside it is not the board's
        prompts[0]["compactions"][0]["aiu"] = None  # an older record without the figure: the chat read once
        self.assertEqual(thinkfacts.saved_of(ask("compact"), prompts, 1, price)[0], round(180000 * 0.3 * 8 / 1e6 - 200000 * 0.3 / 1e6 - 7000 * 3.45 / 1e6, 2))
        prompts[0]["compactions"][0]["ok"] = False
        self.assertEqual(thinkfacts.saved_of(ask("compact"), prompts, 1, price), (None, None))  # it failed: nothing was saved
        tiny = [{"session_id": "a", "at": 80.0, "compactions": [done(95.0, 60000, 59000, aiu=0.2)], "cache_calls": []},
                {"session_id": "a", "at": 100.0, "compactions": [], "cache_calls": [call(101.0, 62000, write=28000)]}]
        self.assertLess(thinkfacts.saved_of(ask("compact"), tiny, 1, price)[0], 0)  # a summing up that hardly made the chat shorter cost more than it saved, and the figure says so
        # a new chat on a cold cache: the old 200k on Sonnet would have been written again; the new chat on Opus wrote 12k and read itself up to 20k in its first prompt
        fresh = [{"session_id": "a", "at": 10.0, "compactions": [], "cache_calls": [call(11.0, 200000)]},
                 {"session_id": "b", "at": 900.0, "compactions": [], "cache_calls": [call(901.0, 12000, OPUS), call(905.0, 20000, OPUS)]},
                 {"session_id": "b", "at": 990.0, "compactions": [], "cache_calls": [call(991.0, 25000, OPUS)]}]
        saved, how = thinkfacts.saved_of(ask("new"), fresh, 1, price)
        self.assertEqual(how, {"kind": "new_chat", "before": 200000, "after": 20000, "calls": 3, "cost": None})
        later = sum((180000 * 0.3 + size * (0.3 - 0.5)) for size in (20000, 25000))  # each later call: the old chat on top, less what the new chat read in to start; and its own size at the other price
        self.assertEqual(saved, round((200000 * 3.75 - 12000 * 6.25 + later) / 1e6, 2))
        self.assertEqual(thinkfacts.saved_of(ask("new", history=None), fresh, 1, price), (None, None))  # the size of the old chat is not known
        self.assertEqual(thinkfacts.saved_of(ask("new"), fresh, 1, lambda model: None), (None, None))  # no price
        self.assertEqual(thinkfacts.saved_of(ask("new"), [fresh[0], dict(fresh[1], cache_calls=[])], 1, price), (None, None))  # the record has no call of the new chat
        # a change to Opus that waited over two messages, then ran on Opus at the pause: claimed once, by the first message, call by call
        wait = lambda: ask("keep", reason="cache_warm_wait", later=OPUS, avoided_credits=1.25)  # noqa: E731
        run = [{"session_id": "a", "at": 100.0, "compactions": [], "cache_calls": [call(101.0, 200000, write=1000), call(102.0, 202000, write=2000)]},
               {"session_id": "a", "at": 200.0, "compactions": [], "cache_calls": [call(201.0, 204000, write=2000)]},
               {"session_id": "a", "at": 900.0, "compactions": [], "cache_calls": [call(901.0, 205000, OPUS, write=205000)]}]
        asked = [wait(), wait(), ask("keep", reason="cache_cold")]
        saved, how = thinkfacts.saved_of(asked[0], run, 0, price, asked=asked)
        first = 200000 * 6.25 - (199000 * 0.3 + 1000 * 3.75)  # Opus would have written the whole chat; Sonnet read it
        others = sum(read * (0.5 - 0.3) + 2000 * (6.25 - 3.75) for read in (200000, 202000))  # then each call at Opus's prices against Sonnet's
        self.assertEqual((saved, how), (round((first + others) / 1e6, 2), {"kind": "wait", "before": 200000, "after": None, "calls": 3, "cost": None}))
        self.assertEqual(thinkfacts.saved_of(asked[1], run, 1, price, asked=asked), (None, None))  # the same rewrite, put off again: not claimed twice
        down = [{"session_id": "a", "at": 100.0, "compactions": [], "cache_calls": [call(101.0 + n, 200000, OPUS, write=1000) for n in range(40)]}]
        self.assertLess(thinkfacts.saved_of(dict(wait(), later=SONNET), down, 0, price, asked=[dict(wait(), later=SONNET)])[0], 0)  # a long wait on the dearer model costs more than the rewrite it put off
        self.assertEqual(thinkfacts.saved_of(dict(wait(), avoided_credits=None), run, 0, price, asked=asked), (None, None))  # a thinking level that waits rewrites no model: no figure
        self.assertEqual(thinkfacts.saved_of(wait(), run, 0, lambda model: None, asked=asked), (None, None))
        # what was paid at once
        for reason in ("switch_now", "history_short", "autorun_down"):
            self.assertEqual(thinkfacts.saved_of(ask("keep", reason=reason, switch_credits=0.6), fresh, 0, price), (-0.6, {"kind": "switch", "before": 200000, "after": None, "calls": None, "cost": 0.6}))
        self.assertEqual(thinkfacts.saved_of(ask("keep"), fresh, 0, price), (None, None))
        for broken in (None, "x", {}):
            self.assertEqual(thinkfacts.saved_of(broken, fresh, 0, price), (None, None))
        self.assertEqual(thinkfacts.saved_of(ask("new"), fresh, 7, price), (None, None))

    def test_a_decision_that_fails_is_recorded_not_hidden(self) -> None:
        from unittest import mock

        self.set_level(2)
        with mock.patch.object(thinklevel, "decide", side_effect=RuntimeError("boom")):
            model, think = thinkfacts.pick(self.root, self.vs, TASK, self.data())
        self.assertEqual((think["reason"], think["level"], think["model"]), ("failed", 2, ""))  # the message goes as before, and the record says the choice was not made
        self.assertIn("failed", thinklevel.REASONS)

    def test_what_the_board_sent_is_read_back_from_the_task(self) -> None:
        self.set_level(1)
        self.go_mark()
        self.assertEqual(self.post("/api/send", {"kind": "go", "step": "act"})[0], 200)
        with chatsend.sent_file(self.root, TASK).open("a", encoding="utf-8") as handle:
            handle.write("not json\n")
        found = thinkfacts.sent_thinks(self.root, TASK)
        self.assertEqual((len(found), found[0][1]["level"], found[0][1]["effort"]), (1, 1, "high"))
        self.assertEqual(thinkfacts.sent_thinks(self.root, "tasks/none"), [])


if __name__ == "__main__":
    import unittest

    unittest.main()
