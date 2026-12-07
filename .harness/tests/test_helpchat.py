"""The Help chat (1.9.8): one chat made on the first question, the same chat for the next, subscribed only while an answer runs, drawn from the link's cache; nothing is read or kept at rest."""

from __future__ import annotations

import time
import unittest
from typing import Any, Dict, List

import support  # noqa: F401 - HARNESS_VSCODE_CLI=off
from test_ahp import FakeHost, TOKEN
from test_boardserve import ServeCase

from core import ahp
from core.messages import text as say
from modules.task import helpchat, vslink


class Models:
    """A link that lists one Haiku with two context sizes, for `model_plan`."""

    def __init__(self, listed: List[Dict[str, Any]]) -> None:
        self.listed = listed

    def model_list(self) -> List[Dict[str, Any]]:
        return self.listed


HAIKU = {"id": "claude-haiku-5.5", "name": "Claude Haiku 5.5", "thinking": None, "context": {"sizes": [{"id": 100000, "label": "100K"}, {"id": 1000000, "label": "1M"}], "default": 1000000}}


class ModelTests(unittest.TestCase):
    def test_haiku_opens_on_the_window_under_the_price_step_never_the_largest(self) -> None:
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder:
            found = helpchat.model_plan(Path(folder), Models([{"id": "gpt-6-luna", "name": "GPT 6 Luna", "thinking": None, "context": None}, HAIKU]))
        self.assertEqual(found, {"id": "claude-haiku-5.5", "config": {"contextSize": 100000}})

    def test_no_haiku_listed_names_no_model(self) -> None:
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(helpchat.model_plan(Path(folder), Models([{"id": "gpt-6-luna", "name": "x", "thinking": None, "context": None}])), {})
            self.assertEqual(helpchat.model_plan(Path(folder), Models([])), {})


class HostCase(ServeCase):
    """The board with a real link and a fake host."""

    def make_link(self) -> Any:
        self.chat = "ahp-chat:/help"
        self.made = 0

        def create(params: Dict[str, Any]) -> Dict[str, Any]:
            self.made += 1
            return {}

        def subscribe(params: Dict[str, Any]) -> Dict[str, Any]:
            channel = params["channel"]
            if channel == self.chat:
                return {"snapshot": {"state": {"status": 1, "turns": [], "activeTurn": None}}}
            if channel.startswith("ahp-session:/"):
                return {"snapshot": {"state": {"defaultChat": self.chat}}}
            return {"snapshot": {"state": {}}}

        self.host = FakeHost({"initialize": {}, "listSessions": {"items": []}, "createSession": create, "subscribe": subscribe, "unsubscribe": None})
        self.addCleanup(self.host.close)

        def opener() -> ahp.Connection:
            link = ahp.Connection(self.host.transport(), TOKEN)
            link.upgrade()
            link.hello()
            return link

        folder = self.root / ".github" / "skills" / "harness-help"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "SKILL.md").write_text("---\nname: harness-help\ndescription: 'Answer a question.'\n---\n# Help\n", encoding="utf-8")
        self.vs = vslink.VsLink(self.root, opener=opener, turn=0.05)
        return self.vs

    def wait(self, check: Any, what: str) -> Any:
        end = time.monotonic() + 10
        while time.monotonic() < end:
            found = check()
            if found:
                return found
            time.sleep(0.05)
        self.fail(what)

    def push(self, action: Dict[str, Any]) -> None:
        self.host.push({"jsonrpc": "2.0", "method": "action", "params": {"channel": self.chat, "action": action}})

    def help(self, body: Dict[str, Any], cookie: str) -> Any:
        return self.request("POST", "/api/skill", dict(body, step="help"), cookie=cookie)

    def methods(self, name: str) -> List[Dict[str, Any]]:
        return [item for item in list(self.host.seen) if item.get("method") == name]

    def started(self) -> List[Dict[str, Any]]:
        return [item["params"]["action"] for item in self.methods("dispatchAction") if item["params"]["action"]["type"] == "chat/turnStarted"]

    def started_n(self, n: int = 1) -> List[Dict[str, Any]]:
        """The turns started, once there are `n`: the fake host's answer to a send comes on its own thread, a moment after the board's reply."""
        return self.wait(lambda: (lambda found: found if len(found) >= n else None)(self.started()), f"{n} turn(s) were not started")

    def subscribed_to_chat(self) -> int:
        return len([item for item in self.methods("subscribe") if item["params"]["channel"] == self.chat])


class AskTests(HostCase):
    def test_nothing_is_read_or_held_before_a_question_and_the_view_of_an_empty_help_is_empty(self) -> None:
        cookie = self.pair()
        self.wait(lambda: self.vs.status()["ready"], "the link is not ready")
        status, data, _ = self.help({"op": "view"}, cookie)
        self.assertEqual((status, data["result"]["held"], data["result"]["items"], data["result"]["running"]), (200, False, [], False))
        self.assertEqual((self.vs.help_chat, self.vs._help_wanted(), self.subscribed_to_chat(), self.made), (None, False, 0, 0))

    def test_a_question_makes_one_chat_with_the_skill_and_no_agent_and_the_answer_is_drawn(self) -> None:
        cookie = self.pair()
        self.wait(lambda: self.vs.status()["ready"], "the link is not ready")
        status, data, _ = self.help({"op": "ask", "words": "why was this call held?", "lang": "en", "fresh": True}, cookie)
        self.assertEqual((status, data["result"]["sent"]), (200, True))
        made = self.methods("createSession")[0]["params"]
        self.assertNotIn("agent", made)
        self.assertEqual((made["config"]["isolation"], made["config"]["autoApprove"]), ("folder", "default"))
        message = self.started_n()[0]["message"]
        self.assertEqual(message["text"], "/harness-help why was this call held?")
        self.assertNotIn("agent", message)
        turn = self.started_n()[0]["turnId"]
        running = self.help({"op": "view"}, cookie)[1]["result"]
        self.assertEqual((running["held"], running["running"], running["stage"]), (True, True, "waking"))
        self.push({"type": "chat/responsePart", "turnId": turn, "part": {"kind": "toolCall", "toolCall": {"toolCallId": "c1", "toolName": "view", "status": "completed", "toolInput": "{\"path\": \"docs/12-guardrails-and-gate.md\"}"}}})
        self.push({"type": "chat/responsePart", "turnId": turn, "part": {"kind": "markdown", "id": "m", "content": "A call is held when **the gate** says so."}})
        shown = self.wait(lambda: (lambda one: one if one["stage"] == "writing" else None)(self.help({"op": "view"}, cookie)[1]["result"]), "the answer did not arrive")
        self.assertEqual([item["k"] for item in shown["items"]], ["tool", "text"])
        self.assertEqual(shown["items"][0]["target"], "docs/12-guardrails-and-gate.md")
        self.assertTrue(shown["items"][1]["blocks"])
        self.push({"type": "chat/usage", "turnId": turn, "usage": {"model": "claude-haiku-5.5", "_meta": {"copilotUsage": {"totalNanoAiu": 450_000_000}}}})
        self.push({"type": "chat/turnComplete", "turnId": turn, "duration": 1000})
        done = self.wait(lambda: (lambda one: one if not one["running"] else None)(self.help({"op": "view"}, cookie)[1]["result"]), "the turn did not end")
        self.assertEqual((done["stage"], done["cost"]["credits"]), ("", 0.45))

    def test_when_the_turn_ends_the_chat_is_let_go_and_a_follow_up_goes_to_the_same_chat(self) -> None:
        cookie = self.pair()
        self.wait(lambda: self.vs.status()["ready"], "the link is not ready")
        self.help({"op": "ask", "words": "first", "lang": "en", "fresh": True}, cookie)
        turn = self.started_n()[0]["turnId"]
        self.push({"type": "chat/responsePart", "turnId": turn, "part": {"kind": "markdown", "id": "m", "content": "One."}})
        self.push({"type": "chat/turnComplete", "turnId": turn, "duration": 1})
        self.wait(lambda: not self.help({"op": "view"}, cookie)[1]["result"]["running"], "the turn did not end")
        self.assertFalse(self.vs._help_wanted())  # nothing keeps the chat: an idle board reads nothing for Help
        self.wait(lambda: self.chat not in self.vs.chats, "the chat was not let go")
        self.assertTrue(self.methods("unsubscribe"))
        again = self.help({"op": "view"}, cookie)[1]["result"]
        self.assertEqual((again["held"], again["running"]), (True, False))  # 1.9.8: a later look (a second tab, a slow page) still gets the finished answer, not "lost" (real test, 2026-12-05)
        self.assertIn("One.", str(again["items"]))
        self.assertFalse(self.vs._help_wanted())  # and reading it subscribes nothing again
        self.assertTrue(self.help({"op": "ask", "words": "second", "lang": "en"}, cookie)[1]["result"]["sent"])
        self.assertEqual((self.made, [item["message"]["text"] for item in self.started_n(2)]), (1, ["/harness-help first", "/harness-help second"]))
        self.assertEqual(self.methods("createSession")[0]["params"]["channel"], self.vs.help_chat["session"])
        self.assertTrue(self.vs._help_wanted())

    def test_fresh_makes_a_new_chat_and_start_over_forgets_the_old_one(self) -> None:
        cookie = self.pair()
        self.wait(lambda: self.vs.status()["ready"], "the link is not ready")
        self.help({"op": "ask", "words": "one", "lang": "en", "fresh": True}, cookie)
        turn = self.started_n()[0]["turnId"]
        self.push({"type": "chat/turnComplete", "turnId": turn, "duration": 1})
        self.wait(lambda: not self.help({"op": "view"}, cookie)[1]["result"]["running"], "the turn did not end")
        self.assertEqual(self.help({"op": "reset"}, cookie)[1]["result"], {"reset": True})
        self.assertIsNone(self.vs.help_chat)
        self.help({"op": "ask", "words": "two", "lang": "en"}, cookie)
        self.assertEqual(self.made, 2)

    def test_a_page_that_goes_silent_lets_the_chat_go(self) -> None:
        cookie = self.pair()
        self.wait(lambda: self.vs.status()["ready"], "the link is not ready")
        self.help({"op": "ask", "words": "one", "lang": "en", "fresh": True}, cookie)
        self.assertTrue(self.vs._help_wanted())
        self.vs.help_seen = time.monotonic() - vslink.HELP_KEEP - 1  # the tab was closed: nobody asks any more
        self.assertTrue(self.vs._help_wanted())  # but the turn still runs: the answer is not lost
        self.push({"type": "chat/turnComplete", "turnId": self.started_n()[0]["turnId"], "duration": 1})
        self.wait(lambda: not self.vs._help_wanted(), "the chat stayed wanted after its turn ended with nobody looking")
        self.wait(lambda: self.chat not in self.vs.chats, "the chat stayed subscribed with nobody looking")

    def test_stop_cancels_the_turn_that_runs_and_refuses_when_none_runs(self) -> None:
        cookie = self.pair()
        self.wait(lambda: self.vs.status()["ready"], "the link is not ready")
        status, data, _ = self.help({"op": "stop"}, cookie)
        self.assertEqual(status, 409)
        self.help({"op": "ask", "words": "one", "lang": "en", "fresh": True}, cookie)
        self.assertEqual(self.help({"op": "stop"}, cookie)[1]["result"], {"stopped": True})
        cancelled = self.wait(lambda: next((item["params"]["action"] for item in self.methods("dispatchAction") if item["params"]["action"]["type"] == "chat/turnCancelled"), None), "no cancel was sent")
        self.assertEqual(cancelled["turnId"], self.started_n()[0]["turnId"])

    def test_a_second_question_while_one_runs_is_refused_in_words(self) -> None:
        cookie = self.pair()
        self.wait(lambda: self.vs.status()["ready"], "the link is not ready")
        self.help({"op": "ask", "words": "one", "lang": "en", "fresh": True}, cookie)
        self.started_n()
        status, data, _ = self.help({"op": "ask", "words": "two", "lang": "en"}, cookie)
        self.assertEqual(status, 409)
        self.assertEqual(data["error"], say("dock.help.busy"))
        self.assertEqual(len(self.started()), 1)

    def test_the_answer_carries_the_chat_and_a_kept_conversation_resumes_it_or_is_told_it_is_gone(self) -> None:
        cookie = self.pair()
        self.wait(lambda: self.vs.status()["ready"], "the link is not ready")
        first = self.help({"op": "ask", "words": "one", "lang": "en", "fresh": True}, cookie)[1]["result"]
        self.assertEqual((first["session"].startswith("ahp-session:/"), first["chat"]), (True, self.chat))
        self.push({"type": "chat/turnComplete", "turnId": self.started_n()[0]["turnId"], "duration": 1})
        self.wait(lambda: not self.help({"op": "view"}, cookie)[1]["result"]["running"], "the turn did not end")
        self.vs.help_forget()  # a board restart: the page still holds the ids
        again = self.help({"op": "ask", "words": "two", "lang": "en", "chat": {"session": first["session"], "chat": first["chat"]}}, cookie)[1]["result"]
        self.assertEqual((again["chat"], self.made, len(self.started_n(2))), (self.chat, 1, 2))
        self.assertEqual(self.help({"op": "ask", "words": "bad", "lang": "en", "chat": {"session": "x", "chat": "y"}}, cookie)[0], 409)

    def test_a_chat_the_host_no_longer_has_is_reported_gone_not_made_again(self) -> None:
        cookie = self.pair()
        self.wait(lambda: self.vs.status()["ready"], "the link is not ready")
        self.host.answers["subscribe"] = lambda params: (_ for _ in ()).throw(ahp.AhpError("unknown channel"))
        got = self.help({"op": "ask", "words": "two", "lang": "en", "chat": {"session": "ahp-session:/gone", "chat": "ahp-chat:/gone"}}, cookie)[1]["result"]
        self.assertEqual(got, {"gone": True})
        self.assertEqual((self.made, self.started()), (0, []))

    def test_the_words_are_checked_as_for_every_one_click_skill(self) -> None:
        cookie = self.pair()
        self.wait(lambda: self.vs.status()["ready"], "the link is not ready")
        for words in ("", "   ", "x" * 2001, "bad\x07words"):
            status, data, _ = self.help({"op": "ask", "words": words, "lang": "en", "fresh": True}, cookie)
            self.assertEqual(status, 409, words[:10])
        self.assertEqual((self.made, self.vs.help_chat), (0, None))

    def test_a_chinese_question_ends_with_the_language_mark_and_an_unpaired_page_is_refused(self) -> None:
        cookie = self.pair()
        self.wait(lambda: self.vs.status()["ready"], "the link is not ready")
        self.help({"op": "ask", "words": "怎么批准", "lang": "zh", "fresh": True}, cookie)
        self.assertEqual(self.started_n()[0]["message"]["text"], "/harness-help 怎么批准 [ZH]")
        self.assertEqual(self.request("POST", "/api/skill", {"step": "help", "op": "view"})[0], 403)

    def test_unknown_op_is_refused(self) -> None:
        cookie = self.pair()
        self.assertEqual(self.help({"op": "nothing"}, cookie)[0], 409)

    def test_help_requests_do_not_touch_the_hub(self) -> None:
        cookie = self.pair()
        self.wait(lambda: self.vs.status()["ready"], "the link is not ready")
        board = self.served_boards[0]
        touched: List[str] = []
        real = board.hub.touch
        board.hub.touch = lambda name="": touched.append(name) or real(name)  # type: ignore[method-assign]
        for _ in range(5):
            self.help({"op": "view"}, cookie)
        self.help({"op": "ask", "words": "one", "lang": "en", "fresh": True}, cookie)
        self.assertEqual(touched, [])


if __name__ == "__main__":
    unittest.main()
