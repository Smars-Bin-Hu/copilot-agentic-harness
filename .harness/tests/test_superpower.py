"""1.10: Super is closed until the person opens it (`superpower`), and its model is the Copilot account's Haiku."""

from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

import support  # noqa: F401 - puts the engine on the path
from modules.task import superbrain, superpower, superspare, vslink
from test_boardserve import ServeCase
from test_superspare import SpareCase, SpareLink

ACCOUNT_HAIKU = {"id": superbrain.MODEL_ID, "name": "Claude Haiku 5.5", "thinking": None}


class PowerLink(SpareLink):
    """A link that lets both chats go, as `VsLink.super_let_go` does."""

    def __init__(self) -> None:
        super().__init__()
        self.models: List[Dict[str, Any]] = [dict(ACCOUNT_HAIKU)]
        self.let_go = 0
        self.slow: List[str] = []  # chats the host still holds after the let-go

    def model_list(self) -> List[Dict[str, Any]]:
        return [dict(item) for item in self.models]

    def super_watch(self, session: str, chat: str) -> None:
        self.watch = (session, chat) if chat else None

    def super_let_go(self) -> List[str]:
        self.let_go += 1
        held = [item for item in ((self.watch or ("", ""))[1], (self.spare or {}).get("chat", "")) if item]
        self.watch, self.spare = None, None
        return held

    def holds(self, chat: str) -> bool:
        return chat in self.slow


class PowerCase(SpareCase):
    def make_link(self) -> Any:
        return PowerLink()

    def setUp(self) -> None:
        super().setUp()
        if not isinstance(self.link, PowerLink):
            self.link = PowerLink()
            self.brain.link = self.link
        self.power = superpower.Power(self.brain, opened=False, sleep=lambda seconds: None, threaded=False)
        self.brain.power = self.power
        for name in ("AGENT_WAIT", "BIND_WAIT", "WARM_WAIT", "STOP_WAIT", "RELEASE_WAIT"):
            self.swap(name, 0.05)

    def swap(self, name: str, value: float) -> None:
        was = getattr(superpower, name)
        setattr(superpower, name, value)
        self.addCleanup(setattr, superpower, name, was)

    def steps(self) -> Dict[str, str]:
        return {item["key"]: item["state"] + (":" + item["note"] if item["note"] else "") for item in self.power.view()["steps"]}


class ClosedTests(PowerCase):
    def test_a_board_that_starts_has_super_closed_and_a_brain_made_without_a_word_is_open(self) -> None:
        self.assertEqual(self.power.view()["state"], "off")
        self.assertEqual(superbrain.Brain(self.root, self.link, lambda: {"rows": []}, threaded=False).power.state, "on")  # the tests and the tools that drive a brain
        self.assertEqual(superbrain.Brain(self.root, self.link, lambda: {"rows": []}, threaded=False, opened=False).power.state, "off")

    def test_closed_words_are_refused_and_no_turn_goes_out(self) -> None:
        self.assertEqual(self.brain.ask("one"), {"ok": False, "why": "off"})
        self.brain.tick()
        self.assertEqual(self.link.sent, [])
        self.assertEqual(self.link.warmups, [])
        self.assertIsNone(self.link.watch)
        self.assertEqual(self.brain.talk()["power"]["state"], "off")
        self.power.open()
        self.say("one")  # opened: they go out
        self.assertEqual(len(self.link.sent), 1)

    def test_closed_the_chat_of_the_day_is_not_bound_again(self) -> None:
        self.power.open()
        self.say("one")
        self.power.close()
        self.assertIsNone(self.link.watch)
        self.brain.tick()
        self.brain.talk()
        self.assertIsNone(self.link.watch)
        self.assertIsNone(self.link.spare)


class OpenTests(PowerCase):
    def test_a_first_open_of_the_day_makes_and_warms_the_standby_and_leaves_the_chat_to_the_first_words(self) -> None:
        self.swap("WARM_WAIT", 0.0)
        view = self.power.open()
        self.assertEqual(view["state"], "on")
        self.assertEqual(view["percent"], 100)
        self.assertEqual(self.steps(), {"agent": "done", "model": "done:Claude Haiku 5.5", "chat": "skip:first", "spare": "done:warming"})
        self.assertEqual(len(self.link.warmups), 1)
        self.assertEqual(superspare.load(self.root)["chat"], self.link.spare["chat"])
        self.assertEqual(self.link.sent, [])

    def test_a_later_open_binds_the_same_two_chats_again_and_makes_none(self) -> None:
        self.power.open()
        self.link.warm()
        self.say("one")
        self.settle()
        self.link.warm() if (self.link.spare_state or {}).get("activeTurn") else None
        chat, spare = self.brain.load()["chat"], superspare.load(self.root)["chat"]
        made = len(self.link.warmups)
        self.power.close()
        self.assertEqual(self.power.view()["state"], "off")
        self.power.open()
        self.assertEqual(self.steps()["chat"], "done:bound")
        self.assertEqual(self.steps()["spare"], "done:bound")
        self.assertEqual(self.link.watch[1], chat)
        self.assertEqual(self.link.spare["chat"], spare)
        self.assertEqual(len(self.link.warmups), made)
        self.assertEqual(self.brain.load()["chat"], chat)

    def test_an_agent_that_never_comes_leaves_super_closed_with_the_reason(self) -> None:
        self.link.ready = False
        view = self.power.open()
        self.assertEqual((view["state"], view["why"]), ("off", "asleep"))
        self.assertEqual(self.steps(), {"agent": "failed", "model": "skip", "chat": "skip", "spare": "skip"})
        self.assertEqual(self.link.warmups, [])

    def test_a_standby_the_host_refuses_does_not_keep_super_closed(self) -> None:
        self.link.spare_refuse = RuntimeError("no")
        self.assertEqual(self.power.open()["state"], "on")
        self.assertEqual(self.steps()["spare"], "failed:none")
        self.say("one")  # Super works without a standby

    def test_open_twice_and_close_while_closed_change_nothing(self) -> None:
        self.power.open()
        self.power.open()
        self.assertEqual(len(self.link.warmups), 1)
        self.power.close()
        self.power.close()
        self.assertEqual(self.link.let_go, 1)


class CloseTests(PowerCase):
    def test_close_stops_the_answer_unbinds_both_chats_and_keeps_them_on_file(self) -> None:
        self.power.open()
        self.say("one")
        self.settle()
        chat, spare = self.brain.load()["chat"], superspare.load(self.root)
        self.assertTrue(self.brain.ask("two").get("ok"))
        self.brain.tick()
        self.assertTrue(self.brain.running(self.brain.load()))
        halted: List[Any] = []
        self.brain.halt = lambda withdraw=False: (halted.append(withdraw), self.link.finish("cut", end="cancelled"), {"ok": True})[-1]  # type: ignore[method-assign]
        view = self.power.close()
        self.assertEqual(halted, [False])
        self.assertEqual(view["state"], "off")
        self.assertEqual(self.steps(), {"turn": "done:stopped", "unbind": "done:2", "release": "done:gone"})
        self.assertIsNone(self.link.watch)
        self.assertIsNone(self.link.spare)
        self.assertEqual(self.brain.watched, "")
        self.assertEqual(self.brain.load()["chat"], chat)
        self.assertEqual(superspare.load(self.root), spare)

    def test_an_idle_super_closes_without_a_stop_and_a_slow_host_is_said(self) -> None:
        self.power.open()
        self.say("one")
        self.link.slow = [self.brain.load()["chat"]]
        self.power.close()
        self.assertEqual(self.steps()["turn"], "skip:idle")
        self.assertEqual(self.steps()["release"], "done:late")
        self.assertEqual(self.power.view()["state"], "off")


class ModelTests(PowerCase):
    def test_super_asks_for_the_account_model(self) -> None:
        self.power.open()
        self.say("one")
        self.assertEqual(self.link.sent[-1]["plan"]["model"]["id"], superbrain.MODEL_ID)
        self.assertEqual(self.power.view()["model"], ACCOUNT_HAIKU["name"])


class LinkTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.vs = vslink.VsLink(Path(folder.name), opener=lambda: None)

    def test_let_go_forgets_both_chats_and_notes_them_so_their_extensions_may_end(self) -> None:
        self.vs.super_watch("ahp-session:/a", "ahp-chat:/a")
        self.vs.super_spare_watch("ahp-session:/b", "ahp-chat:/b")
        self.assertEqual(self.vs.super_let_go(), ["ahp-chat:/a", "ahp-chat:/b"])
        self.assertIsNone(self.vs.super_chat)
        self.assertIsNone(self.vs.super_spare)
        self.assertEqual(sorted(self.vs.let_go_log), ["ahp-chat:/a", "ahp-chat:/b"])
        self.assertFalse(self.vs.holds("ahp-chat:/a"))
        self.assertEqual(self.vs.super_let_go(), [])


class RouteTests(ServeCase):
    def test_a_board_serves_super_closed_and_the_switch_needs_a_paired_browser(self) -> None:
        board = self.served_boards[-1]
        board.brain.power.state = "off"  # as the board made it (`opened=False`); the base case opened it for the other tests
        self.assertEqual(self.request("POST", "/api/super/power", {})[0], 403)  # no cookie
        cookie = self.pair()
        status, data, _ = self.request("POST", "/api/super/power", {}, cookie=cookie)
        self.assertEqual((status, data["ok"], data["power"]["state"]), (200, True, "off"))
        self.assertEqual(self.request("POST", "/api/super/power", {"on": "yes"}, cookie=cookie)[1]["ok"], False)
        self.assertEqual(self.request("POST", "/api/super/pulse", {})[1]["power"], "off")
        self.assertEqual(self.request("POST", "/api/super/talk", {})[1]["power"]["state"], "off")
        found = self.request("POST", "/api/super/ask", {"text": "hi"}, cookie=cookie)[1]
        self.assertEqual((found["ok"], found["why"]), (False, "off"))
        self.assertEqual(self.request("POST", "/api/super/power", {"on": False}, cookie=cookie)[1]["power"]["state"], "off")  # closing a closed Super changes nothing

    def test_reading_the_switch_looks_at_no_task_again_and_using_it_does(self) -> None:
        """The page reads the switch every 0.4 s while Super opens or closes: each read made the board look at every task again."""
        board = self.served_boards[-1]
        board.brain.power.state = "off"
        cookie = self.pair()
        with mock.patch.object(board, "hub", mock.Mock()) as hub:
            for body in ({}, {"on": None}):
                self.assertEqual(self.request("POST", "/api/super/power", body, cookie=cookie)[1]["power"]["state"], "off")
            # The touch comes after the answer is sent: a press on the same board, whose touch is waited for, shows the reads made none.
            self.assertTrue(self.request("POST", "/api/super/power", {"on": False}, cookie=cookie)[1]["ok"])
            deadline = time.time() + 5
            while not hub.touch.called and time.time() < deadline:
                time.sleep(0.01)
            time.sleep(0.1)
            self.assertEqual(hub.touch.call_args_list, [mock.call("")])

    def test_the_board_makes_its_brain_closed(self) -> None:
        import inspect
        from modules.task import boardserve
        self.assertIn("opened=False", inspect.getsource(boardserve))


if __name__ == "__main__":
    unittest.main()
