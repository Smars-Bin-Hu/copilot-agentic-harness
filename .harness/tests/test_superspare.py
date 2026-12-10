"""The two chats of the super agent (`superspare`, 1.9.20): a standby is made and warmed after a turn, a cold chat over the line goes to it, a warm one at the price-step line is compacted after its turn,
the stable block goes again after any compaction, and Super works when there is no standby or a compaction fails. The seconds are in the journal."""

from __future__ import annotations

import json
import time
import unittest
from typing import Any, Dict, List, Optional

import support  # noqa: F401 - puts the engine on the path
from core import ahp
from modules.task import chatctx, superbrain, superhome, superjournal, superspare, vslink
from test_superbrain import FakeLink
from test_supercontext import ContextCase, block, rule


class SpareLink(FakeLink):
    """A link that can hold a standby chat beside the chat, as `VsLink` does."""

    def __init__(self) -> None:
        super().__init__()
        self.spare: Optional[Dict[str, str]] = None
        self.spare_state: Optional[Dict[str, Any]] = None
        self.spare_refuse: Optional[BaseException] = None
        self.warmups: List[Dict[str, Any]] = []
        self.deaf = False

    def super_spare_watch(self, session: str, chat: str) -> None:
        if self.deaf:  # the host does not know the chat: the link never gets its state
            return
        self.spare = {"session": session, "chat": chat} if chat else None
        self.spare_state = self.spare_state or {"turns": [], "activeTurn": None}

    def super_spare_view(self) -> Optional[Dict[str, Any]]:
        return {"state": json.loads(json.dumps(self.spare_state)), "status": "idle"} if self.spare and self.spare_state is not None else None

    def super_send(self, plan: Dict[str, Any], text: str) -> Dict[str, Any]:
        if plan.get("spare"):
            if self.spare_refuse is not None:
                raise self.spare_refuse
            self.made += 1
            self.spare = {"session": f"ahp-session:/s{self.made}", "chat": f"ahp-chat:/c{self.made}"}
            self.spare_state = {"turns": [], "activeTurn": {"id": f"warm-{self.made}", "message": {"text": text}, "responseParts": [], "usage": None}}
            self.warmups.append({"plan": dict(plan), "text": text})
            return {**self.spare, "turn": f"warm-{self.made}"}
        if self.spare and plan["chat"] == self.spare["chat"] and plan["chat"] not in self.lost:
            self.state, self.spare, self.spare_state = {"turns": list((self.spare_state or {}).get("turns") or []), "activeTurn": None}, None, None  # the standby becomes the chat
        return super().super_send(plan, text)

    def warm(self) -> None:
        """The warm-up turn of the standby ended."""
        assert self.spare_state is not None
        self.spare_state = {"turns": [dict(self.spare_state["activeTurn"], state="complete", usage={"inputTokens": 24800, "outputTokens": 4})], "activeTurn": None}


class SpareCase(ContextCase):
    def make_link(self) -> Any:
        return SpareLink()

    def setUp(self) -> None:
        super().setUp()
        if not isinstance(self.link, SpareLink):  # the base case made its own link: give the brain one that can hold a standby
            self.link = SpareLink()
            self.brain.link = self.link

    def settle(self) -> None:
        """One round of the brain, and the standby's own thread to its end."""
        self.brain.tick()
        end = time.monotonic() + 5
        while self.brain.spare_making and time.monotonic() < end:
            time.sleep(0.01)

    def journal(self, what: str = "") -> List[Dict[str, Any]]:
        lines = superjournal.read(self.root, superhome.local_day(superhome.now()))["lines"]  # the journal has its own clock
        return [line for line in lines if line.get("kind") == "chat" and (not what or line.get("what") == what)]

    def texts(self) -> List[str]:
        return [item["text"] for item in self.link.sent]


class StandbyTests(SpareCase):
    def test_a_standby_is_made_and_warmed_after_the_first_turn_and_only_one(self) -> None:
        self.assertIsNone(superspare.load(self.root))
        self.brain.tick()
        self.assertEqual(self.link.warmups, [])  # no chat yet: nothing to stand by for
        self.say("one")
        self.settle()
        self.assertEqual(len(self.link.warmups), 1)
        self.assertEqual(self.link.warmups[0]["text"], superspare.WARM_TEXT)
        self.assertEqual((self.link.warmups[0]["plan"]["session"], self.link.warmups[0]["plan"]["chat"], self.link.warmups[0]["plan"]["spare"]), ("", "", True))
        kept = superspare.load(self.root)
        self.assertEqual(kept["chat"], self.link.spare["chat"])
        self.assertNotEqual(kept["chat"], self.brain.load()["chat"])
        self.assertEqual(self.link.watch[1], self.brain.load()["chat"])  # the chat is still the chat
        self.settle()
        self.settle()
        self.assertEqual(len(self.link.warmups), 1)
        made = self.journal("standby")
        self.assertEqual(len(made), 1)
        self.assertIsInstance(made[0]["secs"], (int, float))
        self.assertEqual([item["text"] for item in self.brain.talk()["messages"] if "standby" in str(item.get("text"))], [])  # the warm-up is no part of the talk

    def test_a_cold_chat_over_the_line_goes_to_the_standby_with_the_handover(self) -> None:
        self.say("teach me", block(rule("Errors first.")) + "\nNoted.")
        self.say("talk one", "answer one")
        self.settle()
        self.link.warm()
        spare, old = dict(self.link.spare), self.brain.load()["chat"]
        made = self.link.made
        self.hold(71000)
        self.age()
        self.say("after the break")
        self.assertEqual(self.link.sent[-1]["plan"]["chat"], spare["chat"])
        self.assertEqual(self.link.made, made)  # no chat was made for the turn: the standby took it
        self.assertEqual(self.brain.load()["chat"], spare["chat"])
        self.assertNotEqual(spare["chat"], old)
        text = self.link.sent[-1]["text"]
        self.assertIn("[R1]", text)  # the handover: the stable block ...
        self.assertIn("Person: talk one", text)  # ... and the last exchanges
        self.assertIsNone(superspare.load(self.root))
        line = self.journal("switch")[-1]
        self.assertEqual((line["standby"], line["reason"], line["size"], line["cache"]), (True, "cold_long", 71000, "cold"))
        self.assertIsInstance(line["secs"], (int, float))
        self.settle()
        self.assertEqual(len(self.link.warmups), 2)  # the next standby is made behind the turn
        self.assertNotEqual(superspare.load(self.root)["chat"], spare["chat"])

    def test_the_warm_up_is_counted_in_the_day_when_it_ends_and_not_twice_once_the_standby_is_the_chat(self) -> None:
        self.say("one")
        self.settle()
        before = self.brain.talk()["spent"]
        self.link.spare_state = {"turns": [dict(self.link.spare_state["activeTurn"], state="complete", usage={"inputTokens": 24800, "outputTokens": 4, "_meta": {"copilotUsage": {"totalNanoAiu": 277000000}}})], "activeTurn": None}
        self.brain.tick()
        self.assertAlmostEqual(self.brain.talk()["spent"], before + 0.277, places=3)  # counted now, while it still stands by
        self.assertEqual(superspare.load(self.root)["counted"], 277000000.0)
        self.brain.tick()
        self.assertAlmostEqual(self.brain.talk()["spent"], before + 0.277, places=3)  # once
        self.hold(71000)
        self.age()
        self.assertEqual(self.brain.load()["warm_nano"], 277000000.0)
        self.assertTrue(self.brain.ask("after the break")["ok"])
        self.assertEqual(self.brain.load()["chat"], self.link.sent[-1]["plan"]["chat"])
        self.assertEqual(self.brain.load()["warm_nano"], 0.0)  # taken off again: the events file of the new chat has the warm-up

    def test_a_standby_whose_warm_up_still_runs_is_not_used_and_super_works(self) -> None:
        self.say("one")
        self.settle()
        made = self.link.made
        self.hold(71000)
        self.age()
        self.say("two")  # the warm-up has not ended: a chat is made for the turn, as before
        self.assertEqual(self.link.made, made + 1)
        self.assertNotEqual(self.link.sent[-1]["plan"]["chat"], self.link.spare["chat"])
        self.assertEqual(self.journal("switch")[-1]["standby"], False)
        self.assertIsNotNone(superspare.load(self.root))  # the standby stays for the next switch

    def test_a_standby_the_host_lost_gives_a_new_chat_with_the_whole_first_turn(self) -> None:
        self.say("one", "answer one")
        self.settle()
        self.link.warm()
        self.link.lost.append(self.link.spare["chat"])
        self.hold(71000)
        self.age()
        self.say("two")
        self.assertNotIn(self.link.sent[-1]["plan"]["chat"], self.link.lost)
        self.assertIn("Person: one", self.link.sent[-1]["text"])
        self.assertIsNone(superspare.load(self.root))
        self.assertEqual(self.journal("switch")[-1]["standby"], False)

    def test_a_standby_that_refuses_the_turn_is_forgotten_and_the_words_go_to_a_new_chat(self) -> None:
        self.say("one", "answer one")
        self.settle()
        self.link.warm()
        standby = self.link.spare["chat"]
        real_send = self.link.super_send

        def send(plan: Dict[str, Any], text: str) -> Dict[str, Any]:
            if plan.get("chat") == standby:
                raise vslink.Refused("not-idle")
            return real_send(plan, text)

        self.link.super_send = send
        self.hold(71000)
        self.age()
        self.say("two")
        self.assertNotIn(self.link.sent[-1]["plan"]["chat"], (standby,))
        self.assertIn("Person: one", self.link.sent[-1]["text"])  # the whole first turn of a new chat
        self.assertEqual(self.brain.load()["queued"], [])
        self.assertIsNone(superspare.load(self.root))

    def test_a_file_that_names_the_chat_in_use_is_no_standby(self) -> None:
        """A board that stopped between the switch and the write of the file: the turn must not "switch" to its own chat."""
        self.say("one", "answer one")
        self.settle()
        self.link.warm()
        rec = self.brain.load()
        superspare.save(self.root, {"session": rec["session"], "chat": rec["chat"], "turn": "x", "made_ts": 1.0})
        self.assertIsNone(superspare.take(self.brain, rec["chat"]))
        self.assertIsNone(superspare.load(self.root))
        superspare.save(self.root, {"session": rec["session"], "chat": rec["chat"], "turn": "x", "made_ts": 1.0})
        self.link.spare = self.link.spare_state = None
        self.settle()  # the round after: the file is cleared
        self.assertIsNone(superspare.load(self.root))
        self.settle()  # and a real standby is made
        self.assertNotEqual(superspare.load(self.root)["chat"], rec["chat"])

    def test_a_standby_the_link_never_gets_is_forgotten_after_a_while_and_made_anew(self) -> None:
        self.say("one", "answer one")
        self.settle()
        old = superspare.load(self.root)["chat"]
        self.link.spare = self.link.spare_state = None  # a board that started since, and the host deleted the chat
        self.link.deaf = True
        self.settle()
        self.assertEqual(superspare.load(self.root)["chat"], old)  # not at once: the link may only be slow
        self.brain.spare_gone -= superspare.GONE
        self.settle()
        self.assertIsNone(superspare.load(self.root))
        self.link.deaf = False
        self.settle()
        self.assertNotEqual(superspare.load(self.root)["chat"], old)

    def test_a_standby_the_link_holds_with_no_state_is_forgotten_too(self) -> None:
        """What the real link gives for a chat the host does not know: a view, and no state in it."""
        self.say("one", "answer one")
        self.settle()
        old = superspare.load(self.root)["chat"]
        self.link.super_spare_view = lambda: {"state": None, "status": "idle"}
        self.settle()
        self.assertEqual(superspare.load(self.root)["chat"], old)
        self.brain.spare_gone -= superspare.GONE
        self.settle()
        self.assertIsNone(superspare.load(self.root))

    def test_a_refusal_of_the_link_itself_keeps_the_standby(self) -> None:
        self.say("one", "answer one")
        self.settle()
        self.link.warm()
        self.hold(71000)
        self.age()
        self.link.refuse = vslink.Refused("not-ready")
        self.brain.ask("two")
        self.assertIsNotNone(superspare.load(self.root))

    def test_a_standby_whose_warm_up_never_ends_is_forgotten_and_made_anew(self) -> None:
        self.say("one", "answer one")
        self.settle()
        kept = superspare.load(self.root)
        self.settle()
        self.assertEqual(superspare.load(self.root)["chat"], kept["chat"])  # a warm-up that runs is waited for
        superspare.save(self.root, dict(kept, made_ts=kept["made_ts"] - superspare.STUCK))
        self.settle()
        self.assertIsNone(superspare.load(self.root))
        self.settle()
        self.assertNotEqual(superspare.load(self.root)["chat"], kept["chat"])

    def test_the_tries_count_again_after_a_standby_was_made(self) -> None:
        self.link.spare_refuse = ahp.AhpError("the host is slow")
        self.say("one")
        self.settle()
        self.assertEqual(self.brain.spare_tries, 1)
        self.link.spare_refuse, self.brain.spare_hold = None, 0.0
        self.settle()
        self.assertIsNotNone(superspare.load(self.root))
        self.assertEqual(self.brain.spare_tries, 0)

    def test_a_standby_that_cannot_be_made_is_tried_three_times_and_super_works(self) -> None:
        self.link.spare_refuse = ahp.AhpError("the host is slow")
        self.say("one")
        for count in range(superspare.TRIES):
            self.settle()
            if count < superspare.TRIES - 1:
                self.brain.spare_hold = 0.0  # the wait between two tries is over
        self.assertEqual(self.link.warmups, [])
        self.assertGreater(self.brain.spare_hold - time.monotonic(), superspare.RETRY)  # the long rest
        self.assertEqual(self.brain.spare_tries, 0)  # three in a row, then a rest: tried again after it, not never
        self.assertIsNone(superspare.load(self.root))
        self.link.spare_refuse = None
        self.settle()
        self.assertIsNone(superspare.load(self.root))  # the rest is not over
        self.brain.spare_hold = 0.0
        self.settle()
        self.assertIsNotNone(superspare.load(self.root))
        self.say("two")
        self.assertEqual(self.brain.talk()["messages"][-1]["role"], "agent")

    def test_no_standby_past_the_daily_limit_and_none_while_words_wait(self) -> None:
        self.say("one")
        rec = self.brain.load()
        rec["prior_nano"] = (superbrain.limit_of(self.root) + 1) * 1e9
        self.brain.save(rec)
        self.settle()
        self.assertEqual(self.link.warmups, [])

    def test_a_link_that_holds_no_standby_changes_nothing(self) -> None:
        self.brain.link = self.link = FakeLink()
        self.say("one")
        self.brain.tick()
        self.assertEqual(len(self.link.sent), 1)
        self.assertIsNone(superspare.load(self.root))


class CompactTests(SpareCase):
    def over(self, tokens: int = 81000) -> None:
        self.say("fill")
        self.settle()
        self.link.warm()
        self.hold(tokens)

    def end_compact(self, after: int) -> None:
        active = self.link.state["activeTurn"]
        self.link.state = {"turns": (self.link.state["turns"] + [dict(active, state="complete", usage={"inputTokens": after, "outputTokens": 0})])[-2:], "activeTurn": None}
        self.link.busy_status = "idle"

    def test_a_warm_chat_at_the_line_is_compacted_after_the_turn_never_before_the_message(self) -> None:
        self.say("teach me", block(rule("Errors first.")) + "\nNoted.")
        self.over()
        self.say("the message goes first")  # warm and over the line: the message is not held up
        self.assertEqual(self.texts()[-1].split("\n")[0], superbrain.MARKER)
        self.assertNotIn(chatctx.COMPACT_TEXT, self.texts())
        self.hold(82000)
        self.settle()  # the turn ended: now the compaction
        self.assertEqual(self.texts()[-1], chatctx.COMPACT_TEXT)
        self.assertIsNone(self.link.sent[-1]["plan"]["model"])  # the chat keeps its own model
        self.assertEqual(self.brain.load()["compact"]["before"], 82000)
        got = self.brain.ask("typed while it compacts")
        self.assertEqual((got["ok"], got.get("queued")), (True, True))  # it waits behind the compaction, and goes out after it
        self.settle()
        self.assertEqual(self.texts().count(chatctx.COMPACT_TEXT), 1)  # not sent twice while it runs
        self.end_compact(30000)
        self.settle()
        rec = self.brain.load()
        self.assertIsNone(rec["compact"])
        self.assertFalse(rec["switch"])
        line = self.journal("compact")[-1]
        self.assertEqual((line["by"], line["ok"], line["before"], line["after"]), ("harness", True, 82000, 30000))
        self.assertIsInstance(line["secs"], (int, float))
        self.settle()
        text = self.texts()[-1]
        self.assertIn("typed while it compacts", text)
        self.assertIn("[R1]", text)  # after a compaction the stable block goes again
        self.assertFalse([item for item in self.brain.load()["exchanges"][:-1] if item.get("chats")])  # and what the chat was given of the tasks' chats counts as not given
        self.assertEqual(self.link.sent[-1]["plan"]["chat"], rec["chat"])  # the same chat goes on
        self.assertEqual([item for item in self.brain.talk()["messages"] if chatctx.COMPACT_TEXT in str(item.get("text"))], [])  # no part of the talk

    def test_words_that_come_right_after_the_compaction_ended_before_the_next_round_carry_the_block(self) -> None:
        self.say("teach me", block(rule("Errors first.")) + "\nNoted.")
        self.over()
        self.hold(82000)
        self.settle()
        self.end_compact(30000)  # ended, and no round of the brain since
        self.say("at once")
        self.assertIn("[R1]", self.texts()[-1])
        self.assertIsNone(self.brain.load()["compact"])

    def test_a_compaction_that_left_the_chat_over_the_line_is_not_sent_again(self) -> None:
        """Seen on the real host: a second `/compact` right after the first is answered "nothing to compact"."""
        self.over()
        self.hold(90000)
        self.settle()
        self.assertEqual(self.texts().count(chatctx.COMPACT_TEXT), 1)
        self.end_compact(80500)  # smaller, and still over the line
        self.settle()
        self.settle()
        self.assertEqual(self.texts().count(chatctx.COMPACT_TEXT), 1)
        self.assertTrue(self.brain.load()["switch"])  # the next turn leaves the chat

    def test_a_compaction_that_did_not_work_leaves_the_chat_at_the_next_turn_warm_or_not(self) -> None:
        self.over()
        self.settle()
        self.assertEqual(self.texts()[-1], chatctx.COMPACT_TEXT)
        spare = dict(self.link.spare)
        self.end_compact(81500)  # nothing dropped
        self.settle()
        self.assertEqual(self.journal("compact")[-1]["ok"], False)
        self.assertTrue(self.brain.load()["switch"])
        self.settle()
        self.assertEqual(self.texts().count(chatctx.COMPACT_TEXT), 1)  # not tried again
        self.say("goes on")  # the cache is warm, and still the chat is left: over 100,000 every call costs five times
        self.assertEqual(self.link.sent[-1]["plan"]["chat"], spare["chat"])
        self.assertEqual(self.journal("switch")[-1]["reason"], "compact_failed")
        self.assertFalse(self.brain.load()["switch"])

    def test_a_compaction_that_cannot_be_sent_leaves_super_usable(self) -> None:
        self.over()
        self.link.refuse = vslink.Refused("not-ready")
        self.settle()
        self.assertIsNone(self.brain.load()["compact"])
        self.link.refuse = None
        self.say("still here")
        self.assertEqual(self.brain.talk()["messages"][-1]["role"], "agent")

    def test_under_the_line_or_cold_nothing_is_compacted(self) -> None:
        self.over(79000)
        self.settle()
        self.assertNotIn(chatctx.COMPACT_TEXT, self.texts())
        self.hold(90000)
        self.age()  # cold: a compaction would write the whole chat again first; the next turn switches
        self.settle()
        self.assertNotIn(chatctx.COMPACT_TEXT, self.texts())

    def test_a_compaction_of_copilots_own_is_noticed_and_the_block_goes_again(self) -> None:
        self.say("teach me", block(rule("Errors first.")) + "\nNoted.")
        self.say("two")
        self.hold(60000)
        self.settle()
        self.say("three")
        self.assertNotIn("[R1]", self.texts()[-1])
        self.hold(20000)  # the chat holds a third of what it held: Copilot summed it up
        self.settle()
        self.assertEqual((self.journal("compact")[-1]["by"], self.journal("compact")[-1]["before"], self.journal("compact")[-1]["after"]), ("copilot", 60000, 20000))
        self.say("four")
        self.assertIn("[R1]", self.texts()[-1])
        self.say("five")
        self.assertNotIn("[R1]", self.texts()[-1])  # once


class PlanTests(SpareCase):
    def test_the_model_asks_for_its_large_window_when_it_offers_one(self) -> None:
        self.link.model_list = lambda: [{"id": superbrain.MODEL_ID, "thinking": None, "context": {"sizes": [{"id": 100000}, {"id": 936000}]}}]  # type: ignore[method-assign]
        self.say("one")
        self.assertEqual(self.link.sent[-1]["plan"]["model"], {"id": superbrain.MODEL_ID, "config": {"contextSize": 936000}})

    def test_the_line_is_the_policys(self) -> None:
        self.assertEqual(superspare.lines(self.root, superbrain.MODEL_ID), {"new": 70000.0, "compact": 80000.0})
        self.assertEqual(superspare.lines(self.root, "some-other-model")["compact"], float(superspare.COMPACT_TOKENS))


class LinkTests(unittest.TestCase):
    """`VsLink` keeps the standby beside the chat: it is wanted like the chat, so chat-reclaim never lets it go."""

    def setUp(self) -> None:
        import tempfile
        from pathlib import Path
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.vs = vslink.VsLink(Path(folder.name), opener=lambda: None)

    def test_the_standby_is_held_and_becomes_the_chat(self) -> None:
        self.vs.super_watch("ahp-session:/a", "ahp-chat:/a")
        self.vs.super_spare_watch("ahp-session:/b", "ahp-chat:/b")
        self.assertEqual(self.vs.super_spare, {"session": "ahp-session:/b", "chat": "ahp-chat:/b"})
        self.vs.super_watch("ahp-session:/b", "ahp-chat:/b")
        self.assertIsNone(self.vs.super_spare)
        self.assertEqual(self.vs.super_chat["chat"], "ahp-chat:/b")
        self.vs.super_spare_watch("ahp-session:/b", "ahp-chat:/b")  # the chat itself is never its own standby
        self.assertIsNone(self.vs.super_spare)
        self.assertIsNone(self.vs.super_spare_view())  # the link is not ready


if __name__ == "__main__":
    unittest.main()
