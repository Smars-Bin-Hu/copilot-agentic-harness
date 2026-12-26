"""The super agent chat (1.8.1, steps 5 and 7): the digest, one chat a day, the refusals, the spend, the conversation read back, and the routes."""

from __future__ import annotations

import base64
import json
import os
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest import mock

import support  # noqa: F401 - puts the engine on the path
from core import ahp, copilot_events, messages, meter, schema
from modules.gate import superagent
from modules.task import policy, superact, superbrain, superroute, superview, vslink
from test_ahp import FakeHost, TOKEN
from test_boardserve import ServeCase
from test_superview import result, row

REPO = Path(__file__).resolve().parents[2]
NANO = 1_000_000_000
DAY = datetime(2026, 11, 17, 9, 30)


def many(count: int) -> Dict[str, Any]:
    return result(*[row(f"task-{index:03d}-" + "n" * 40, "plan" if index % 2 else "", 60 * index) for index in range(count)])


class FakeLink:
    """What `Brain` asks of the link: the cache views and one send. `turns` is the chat's snapshot, which the test moves on with `finish`."""

    def __init__(self) -> None:
        self.ready = True
        self.watch: Optional[tuple] = None
        self.state: Dict[str, Any] = {"turns": [], "activeTurn": None}
        self.busy_status = "idle"
        self.sent: List[Dict[str, Any]] = []
        self.refuse: Optional[BaseException] = None
        self.guard: Dict[str, Any] = {}  # what the guard says of the super chat (`guard_of(SUPER_KEY)`)
        self.lost: List[str] = []  # chat ids the host does not know any more
        self.made = 0

    def status(self) -> Dict[str, Any]:
        return {"ready": self.ready}

    def guard_of(self, key: str) -> Dict[str, Any]:
        return dict(self.guard) if key == vslink.SUPER_KEY else {}

    def model_list(self) -> List[Dict[str, Any]]:
        return [{"id": superbrain.MODEL_ID, "thinking": None}]

    def super_watch(self, session: str, chat: str) -> None:
        self.watch = (session, chat)

    def super_view(self) -> Optional[Dict[str, Any]]:
        return {"state": json.loads(json.dumps(self.state)), "status": self.busy_status} if self.ready and self.watch else None

    def super_send(self, plan: Dict[str, Any], text: str) -> Dict[str, Any]:
        if self.refuse is not None:
            raise self.refuse
        if plan["chat"] in self.lost:
            raise ahp.AhpError("no such chat")
        if not plan["chat"]:
            self.made += 1
            plan = dict(plan, session=f"ahp-session:/s{self.made}", chat=f"ahp-chat:/c{self.made}")
            self.state = {"turns": [], "activeTurn": None}
        turn = f"turn-{len(self.sent) + 1}"
        self.sent.append({"plan": plan, "text": text, "turn": turn})
        self.watch = (plan["session"], plan["chat"])
        self.state["activeTurn"] = {"id": turn, "startedAt": "2026-11-17T09:30:00Z", "message": {"text": text}, "responseParts": [], "usage": None}
        self.busy_status = "busy"
        return {"session": plan["session"], "chat": plan["chat"], "turn": turn}

    def super_stop(self) -> Dict[str, Any]:
        self.stops = getattr(self, "stops", 0) + 1
        if self.state["activeTurn"] is None:
            raise vslink.Refused("no-turn")
        self.finish("", credits=None, end="cancelled")
        return {"stopped": True}

    def finish(self, reply: str, credits: Optional[float] = 0.24, end: str = "complete", sdk: str = "sdk-1") -> None:
        active = self.state["activeTurn"]
        meta: Dict[str, Any] = {"vscode.modelCall": {"sdkSessionId": sdk}}
        if credits is not None:
            meta["copilotUsage"] = {"totalNanoAiu": int(credits * NANO)}
        done = dict(active, state=end, usage={"model": "claude-haiku-5.5", "_meta": meta}, responseParts=[{"kind": "toolCall", "toolCall": {"toolName": "view"}}, {"kind": "markdown", "id": "m", "content": reply}])
        self.state = {"turns": (self.state["turns"] + [done])[-2:], "activeTurn": None}
        self.busy_status = "idle"


class BrainCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "repo"
        self.home = Path(folder.name) / "copilot"
        self.root.mkdir()
        patch = mock.patch.dict(os.environ, {copilot_events.HOME_ENV: str(self.home)})
        patch.start()
        self.addCleanup(patch.stop)
        self.when = DAY
        self.link = FakeLink()
        self.rows = many(4)
        self.brain = superbrain.Brain(self.root, self.link, lambda: self.rows, now=lambda: self.when, threaded=False)

    def events(self, sdk: str, *credits: float, partial: str = "") -> None:
        path = self.home / "session-state" / sdk / copilot_events.FILE_NAME
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as handle:
            for value in credits:
                handle.write(json.dumps({"type": "session.usage_record", "data": {"usage": {"model": "m", "copilotUsage": {"totalNanoAiu": int(value * NANO)}}}}) + "\n")
            handle.write(partial)


class DigestTests(unittest.TestCase):
    def test_it_is_short_names_and_ids_only_and_the_waits_come_first(self) -> None:
        view = superview.build(result(row("idle-one"), row("work-one", state="working"), row("old", "plan", 7300), row("new", "req", 90), row("blocked", "confirm", 30)))
        text = superbrain.digest(view, "09:30")
        lines = text.splitlines()
        self.assertEqual(lines[0], "Open tasks: 5 (3 wait for the person, 1 working, 1 idle). As of 09:30.")
        self.assertEqual([line.split(" ")[1] for line in lines[1:]], ["blocked", "old", "new", "idle-one", "work-one"])  # blocks, then decisions (longest wait first), then the rest
        self.assertIn("- old (work): needs the person | waits for: plan - text plan | 2h01m", text)
        self.assertIn("- work-one (work): working", text)
        self.assertNotIn("tip plan", text)  # the long detail stays out

    def test_a_big_board_is_cut_to_the_limit_and_says_how_many_are_not_shown(self) -> None:
        text = superbrain.digest(superview.build(many(300)))
        self.assertLessEqual(len(text), superbrain.DIGEST_CHARS)
        self.assertRegex(text.splitlines()[-1], r"^\(\+\d+ more tasks not shown\)$")
        shown = len([line for line in text.splitlines() if line.startswith("- ")])
        self.assertEqual(int(text.splitlines()[-1].split("+")[1].split(" ")[0]) + shown, 300)

    def test_an_empty_board_and_long_names_and_titles(self) -> None:
        self.assertEqual(superbrain.digest(superview.build(result())), "Open tasks: 0 (0 wait for the person, 0 working, 0 idle).\nNo task is open.")
        line = superbrain.digest(superview.build(result(row("x" * 500, "plan", 5, waiting="y" * 500)))).splitlines()[1]
        self.assertLess(len(line), 250)
        self.assertIn("…", line)

    def test_the_marks_paused_with_and_without_a_chat_autorun_checks_todo_links(self) -> None:
        rows = result(row("a-task", paused_since="2026-11-20T10:00:00+00:00", paused_by="person", chat={"bound": True, "state": "idle"}),
                      row("b-task", paused_since="2026-11-20T10:00:00+00:00", chat={"bound": False, "why": "x"}),
                      row("c-task", state="working", autorun=True, checks={"n": 2}, todo={"done": 1, "total": 4}, links=[{"ref": "wi:1"}, {"ref": "wi:2"}], chat={"bound": True, "state": "busy"}),
                      row("d-task", chat={"bound": True, "state": "error"}, checks={"n": 0}, todo={"done": 0, "total": 0}))
        lines = {line.split(" ")[1]: line for line in superbrain.digest(superview.build(rows), rows=rows["rows"]).splitlines()[1:]}
        self.assertTrue(lines["a-task"].endswith(": idle | paused | chat: idle"))
        self.assertTrue(lines["b-task"].endswith(": idle | paused | chat: none"))
        self.assertTrue(lines["c-task"].endswith(": working | chat: working | autorun | checks 2 | todo 1/4 | links wi:1,wi:2"))
        self.assertTrue(lines["d-task"].endswith(": idle | chat: error"))  # no checks, no todo: nothing written

    def test_a_row_with_nothing_extra_has_the_old_line_and_the_limit_holds(self) -> None:
        self.assertEqual(superbrain.digest(superview.build(result(row("x"))), rows=[row("x")]).splitlines()[1], "- x (work): idle")
        big = many(300)
        for one in big["rows"]:
            one.update(autorun=True, checks={"n": 3}, todo={"done": 1, "total": 9}, chat={"bound": True, "state": "idle"}, links=[{"ref": "wi:" + "9" * 30}])
        self.assertLessEqual(len(superbrain.digest(superview.build(big), rows=big["rows"])), superbrain.DIGEST_CHARS)


class ChatTests(BrainCase):
    def task_files(self, name: str, **files: str) -> None:
        folder = self.root / name
        folder.mkdir(parents=True, exist_ok=True)
        for file, text in files.items():
            (folder / file).write_text(text, encoding="utf-8")

    def test_the_brief_of_a_named_task_comes_after_the_digest_and_before_the_words(self) -> None:
        name = self.rows["rows"][2]["task"]
        self.task_files(name, **{"TASK.md": "- **Status**: in progress\n"})
        self.assertEqual(self.brain.ask(f"look at {name}"), {"ok": True})
        text = self.link.sent[0]["text"]
        self.assertIn(f"Brief of {name}:\nstatus: in progress", text)
        self.assertLess(text.index("Open tasks: 4"), text.index("Brief of "))
        self.assertTrue(text.endswith(f"Person asks: look at {name}"))
        self.assertLessEqual(text.count("Brief of "), 2)  # the named one, and the top waiting one

    def test_after_a_pick_the_picked_task_has_the_brief_and_the_one_not_picked_has_none(self) -> None:  # walk W7-04
        self.rows = result(row("fx-rate-backfill", "accept", 600), row("reconcile-revenue-finance"), row("q3-revenue-recon"))
        self.brain.ask("what is the recon task doing?")  # no pick: the words name the first one (a start of its name)
        self.assertIn("Brief of reconcile-revenue-finance:", self.link.sent[-1]["text"])
        self.link.finish("Two recon tasks are open. Which one do you mean?")
        self.brain.ask("what is the recon task doing?", picked={"ref": "The  recon task", "task": "q3-revenue-recon"})
        text = self.link.sent[-1]["text"]
        self.assertIn('The person picked q3-revenue-recon for "The recon task".', text)
        self.assertIn("Brief of q3-revenue-recon:", text)
        self.assertNotIn("Brief of reconcile-revenue-finance:", text)
        self.assertIn("Brief of fx-rate-backfill:", text)  # the top waiting one, as before

    def test_the_summary_has_only_the_top_waiting_brief(self) -> None:
        self.assertEqual(self.brain.summary(), {"ok": True})
        text = self.link.sent[0]["text"]
        self.assertEqual(text.count("Brief of "), 1)
        self.assertLess(text.index("Brief of "), text.index(superbrain.SUMMARY_ASK))
    def test_the_message_starts_with_the_mark_and_carries_the_digest_and_the_words(self) -> None:
        self.assertEqual(self.brain.ask("  what first?  "), {"ok": True})
        sent = self.link.sent[0]
        self.assertTrue(sent["text"].startswith(superagent.MARKER + "\n"))
        self.assertTrue(superagent.is_marker(sent["text"]))
        self.assertIn("Open tasks: 4", sent["text"])
        self.assertTrue(sent["text"].endswith("Person asks: what first?"))
        self.assertEqual(sent["plan"]["agent"], "file://" + str(self.root).replace("\\", "/") + "/.github/agents/super.agent.md")
        self.assertEqual((sent["plan"]["model"], sent["plan"]["approve"]), ({"id": "claude-haiku-5.5"}, "default"))

    def test_the_message_says_who_the_words_may_mean_or_whom_the_person_picked_and_nothing_when_a_task_is_named(self) -> None:
        first = superview.name_of(self.rows["rows"][0])
        self.rows["rows"][0]["title"] = "Nightly load of orders"
        self.brain.ask("what about the nightly load")
        sent = self.link.sent[-1]["text"]
        self.assertIn(f"\n\nCandidates: {first}\n\nPerson asks: what about the nightly load", sent)
        self.link.finish("Which one?")
        self.brain.ask("what about the nightly load", picked={"ref": "nightly load", "task": first})
        self.assertIn(f'\n\nThe person picked {first} for "nightly load".\n\nPerson asks: ', self.link.sent[-1]["text"])
        self.link.finish("Ok.")
        self.brain.ask(f"what about {first}")
        self.assertNotIn("Candidates:", self.link.sent[-1]["text"])
        self.assertNotIn("The person picked", self.link.sent[-1]["text"])
        self.link.finish("Ok.")
        self.brain.summary()
        self.assertNotIn("Candidates:", self.link.sent[-1]["text"])

    def test_the_summary_is_a_fixed_request(self) -> None:
        self.assertEqual(self.brain.summary(), {"ok": True})
        self.assertTrue(self.link.sent[0]["text"].endswith(superbrain.SUMMARY_ASK + self.brain.lang_line()))  # E1: a button's request carries the reply language as the advice does
        self.assertIn(superbrain.LANG_LINES["zh"], self.link.sent[0]["text"])  # the person chose none: the board's language (zh in these tests)
        self.assertEqual(self.brain.talk()["messages"][0], {"id": "turn-1:you", "role": "you", "text": superbrain.SUMMARY_SHOWN, "at": mock.ANY, "kind": "summary", "open": True})

    def test_the_summary_follows_the_reply_language_the_person_chose_last(self) -> None:  # E1: every request the board composes itself (a button, advice, stop summaries) takes `lang_line`
        self.brain.ask("hello", lang="en")
        self.link.finish("Ok.")
        self.assertEqual(self.brain.summary(), {"ok": True})
        self.assertTrue(self.link.sent[-1]["text"].endswith(superbrain.SUMMARY_ASK + "\n\n" + superbrain.LANG_LINES["en"]))
        self.assertIn(superbrain.SUMMARY_SHOWN, [item["text"] for item in self.brain.talk()["messages"]])  # the chat shows the short words, not the line

    def test_one_chat_a_day_and_a_new_one_the_next_day(self) -> None:
        self.brain.ask("one")
        self.link.finish("a")
        self.brain.ask("two")
        self.assertEqual(self.link.sent[0]["plan"]["chat"], "ahp-chat:/c1")  # made by the first send
        self.assertEqual((self.link.sent[1]["plan"]["session"], self.link.made), ("ahp-session:/s1", 1))
        self.link.finish("b")
        self.when = DAY + timedelta(days=1)
        self.assertEqual(self.brain.talk()["messages"], [])  # a new day starts empty
        self.brain.ask("three")
        self.assertEqual(self.link.made, 2)
        self.assertEqual(self.link.sent[2]["plan"]["chat"], "ahp-chat:/c2")

    def test_the_chat_is_kept_in_a_file_and_a_new_brain_goes_on_with_it(self) -> None:
        self.brain.ask("one")
        self.link.finish("a")
        again = superbrain.Brain(self.root, self.link, lambda: self.rows, now=lambda: self.when, threaded=False)
        again.ask("two")
        self.assertEqual(self.link.made, 1)
        self.assertEqual([item["role"] for item in again.talk()["messages"]], ["you", "agent", "you"])
        self.assertTrue((self.root / ".harness" / "runtime" / "super.json").is_file())

    def test_a_chat_the_host_lost_is_made_again_and_what_it_spent_stays_counted(self) -> None:
        self.brain.ask("one")
        self.link.finish("a", credits=None)
        self.events("sdk-1", 2.0)
        self.assertEqual(self.brain.talk()["spent"], 2.0)
        self.link.lost.append("ahp-chat:/c1")
        self.assertEqual(self.brain.ask("two"), {"ok": True})
        self.assertEqual(self.link.made, 2)
        self.assertEqual(self.brain.talk()["spent"], 2.0)


class RefusalTests(BrainCase):
    def test_asleep_when_vs_code_is_not_linked(self) -> None:
        self.link.ready = False
        self.assertEqual(self.brain.ask("hi"), {"ok": False, "why": "asleep"})
        self.assertEqual(self.brain.summary(), {"ok": False, "why": "asleep"})
        self.assertEqual((self.link.sent, self.brain.talk()["state"]), ([], "asleep"))

    def test_a_chat_made_after_a_timeout_is_kept_and_used_next(self) -> None:
        """The wait ended while the link was making the chat: the next ask goes to that chat, not to a second one (its spend stays in one place)."""
        self.link.refuse = vslink.Refused("timeout")
        self.link.super_chat = {"session": "ahp-session:/late", "chat": "ahp-chat:/late"}
        self.assertEqual(self.brain.ask("hi"), {"ok": False, "why": "timeout"})
        self.link.refuse = None
        self.assertEqual(self.brain.ask("hi"), {"ok": True})
        self.assertEqual((self.link.made, self.link.sent[-1]["plan"]["chat"]), (0, "ahp-chat:/late"))

    def test_a_link_that_refuses_is_told_in_the_same_words(self) -> None:
        for why, wanted in (("off", "asleep"), ("not-ready", "asleep"), ("timeout", "timeout")):
            self.link.refuse = vslink.Refused(why)
            self.assertEqual(self.brain.ask("hi"), {"ok": False, "why": wanted})
        self.link.refuse = vslink.Refused("not-idle")
        self.assertEqual(self.brain.summary(), {"ok": False, "why": "busy"})  # the host runs a turn this board did not send: words typed then wait (the summary does not)
        self.link.refuse = RuntimeError("boom")
        self.assertEqual(self.brain.ask("hi"), {"ok": False, "why": "error"})
        self.link.refuse = None
        self.assertEqual(self.brain.ask("hi"), {"ok": True})  # nothing was left half done

    def test_words_nobody_could_judge_wait_with_the_reason_and_go_out_once_the_extension_is_on(self) -> None:
        self.link.refuse = vslink.Refused(superbrain.GUARDED)  # play feedback 1 (2026-12-01): the page said "not available", the words were gone, and there was no button
        self.link.guard = {"state": "off", "why": "off", "at": "t", "call": ""}
        got = self.brain.ask("accept this fx-rate-backfill")
        self.assertEqual((got["ok"], got["queued"], got["why"], got["guard"]["why"], got["guard"]["reason"]), (True, True, "unguarded", "off", messages.text("guard.why.off")))
        self.assertEqual(self.link.sent, [])
        talk = self.brain.talk()
        self.assertEqual([(item["text"], item.get("why")) for item in talk["messages"] if item.get("queued")], [("accept this fx-rate-backfill", "unguarded")])
        self.assertEqual(talk["guard"]["why"], "off")
        self.link.refuse, self.link.guard = None, {}  # the person pressed Turn on and send: the link's guard is clear
        self.brain.tick()
        self.assertEqual(self.link.sent, [])  # not before RETRY_AFTER on its own
        self.assertTrue(self.brain.retry_now())
        self.brain.tick()
        self.assertEqual(len(self.link.sent), 1)
        self.assertTrue(self.link.sent[0]["text"].endswith("Person asks: accept this fx-rate-backfill"))
        self.assertNotIn("guard", self.brain.talk())
        self.assertFalse(self.brain.retry_now())

    def test_busy_while_a_turn_runs_and_free_when_it_ends(self) -> None:
        self.assertTrue(self.brain.ask("one")["ok"])
        self.assertEqual(self.brain.talk()["state"], "thinking")
        self.assertEqual(self.brain.summary(), {"ok": False, "why": "busy"})  # only typed words wait
        self.link.finish("done")
        self.assertEqual(self.brain.talk()["state"], "idle")
        self.assertEqual(self.brain.ask("two"), {"ok": True})
        self.assertEqual(len(self.link.sent), 2)

    def test_busy_when_the_chat_runs_a_turn_this_board_did_not_record(self) -> None:
        self.brain.ask("one")
        self.link.finish("a")
        self.link.state["activeTurn"] = {"id": "typed-in-vs-code", "responseParts": []}
        self.assertEqual(self.brain.summary(), {"ok": False, "why": "busy"})
        self.link.busy_status = "busy"  # no snapshot of the chat yet: the status of the session decides
        self.link.state = None
        self.assertEqual(self.brain.summary(), {"ok": False, "why": "busy"})

    def test_busy_while_a_send_is_on_its_way(self) -> None:
        self.brain.sending = True
        self.assertEqual(self.brain.summary(), {"ok": False, "why": "busy"})

    def test_empty_and_long_words(self) -> None:
        self.assertEqual(self.brain.ask("   "), {"ok": False, "why": "empty"})
        self.assertEqual(self.brain.ask(None), {"ok": False, "why": "empty"})
        self.assertEqual(self.brain.ask("x" * (superbrain.MAX_TEXT + 1)), {"ok": False, "why": "long"})
        self.assertEqual(self.brain.ask("x" * superbrain.MAX_TEXT), {"ok": True})

    def test_at_the_limit_nothing_new_is_sent_and_the_state_is_tired(self) -> None:
        with mock.patch.object(superbrain, "limit_of", return_value=1.0):
            self.brain.ask("one")
            self.link.finish("a", credits=1.0)
            self.assertEqual(self.brain.talk()["state"], "tired")
            self.assertEqual(self.brain.ask("two"), {"ok": False, "why": "limit"})
            self.assertEqual(self.brain.summary(), {"ok": False, "why": "limit"})
            self.assertEqual(len(self.link.sent), 1)
        with mock.patch.object(superbrain, "limit_of", return_value=1.01):
            self.assertEqual(self.brain.ask("two"), {"ok": True})

    def test_a_new_day_has_a_new_budget(self) -> None:
        with mock.patch.object(superbrain, "limit_of", return_value=1.0):
            self.brain.ask("one")
            self.link.finish("a", credits=5.0)
            self.assertEqual(self.brain.ask("two"), {"ok": False, "why": "limit"})
            self.when = DAY + timedelta(days=1)
            self.assertEqual(self.brain.ask("three"), {"ok": True})
            self.assertEqual(self.brain.talk()["spent"], 0.0)


class QueueTests(BrainCase):
    def queued(self) -> List[Dict[str, Any]]:
        return [item for item in self.brain.talk()["messages"] if item.get("queued")]

    def test_three_sentences_in_a_row_the_rest_wait_and_go_out_as_one_marked_turn(self) -> None:
        self.assertEqual(self.brain.ask("one"), {"ok": True})
        second, third = self.brain.ask("two"), self.brain.ask("three")
        for got in (second, third):
            self.assertEqual((got["ok"], got["queued"]), (True, True))
            self.assertTrue(got["id"])
        self.assertEqual(len(self.link.sent), 1)  # nothing goes to the host while the first runs
        self.link.finish("a")
        self.brain.tick()
        self.assertEqual(len(self.link.sent), 2)
        text = self.link.sent[1]["text"]
        self.assertTrue(text.startswith("/harness-super\n"))
        self.assertTrue(text.endswith(superbrain.SEVERAL + "\n1) two\n2) three"))
        self.assertEqual(self.brain.load()["exchanges"][-1]["you"], "two\nthree")  # the words later code looks for a task name in
        self.assertEqual(self.brain.load()["queued"], [])

    def test_words_that_went_out_are_not_sent_again_when_the_record_could_not_be_written(self) -> None:
        self.brain.ask("one")
        self.brain.ask("two")
        self.link.finish("a")
        with mock.patch.object(superbrain, "atomic_write", side_effect=OSError("disk full")):
            self.brain.tick()  # the words go out; the write that drops them from the file fails
        self.assertEqual(len(self.link.sent), 2)
        self.assertEqual(self.queued(), [])  # not shown as waiting: the host has them
        self.link.finish("b")
        for _ in range(3):  # without the memory of what was sent, each of these would send "two" once more
            self.brain.tick()
        self.assertEqual(len(self.link.sent), 2)

    def test_talk_shows_the_waiting_words_after_the_exchanges_and_then_a_normal_exchange(self) -> None:
        self.brain.ask("one")
        self.brain.ask("two")
        self.brain.ask("three")
        shown = self.brain.talk()["messages"]
        self.assertEqual([(item["role"], item["text"], item.get("queued")) for item in shown], [("you", "one", None), ("you", "two", True), ("you", "three", True)])
        self.assertTrue(all(item["id"] and item["at"] for item in shown))
        self.link.finish("a")
        self.brain.tick()
        shown = self.brain.talk()["messages"]
        self.assertEqual([(item["role"], item["text"], item.get("queued")) for item in shown], [("you", "one", None), ("agent", "a", None), ("you", "two", None), ("you", "three", None)])
        self.assertEqual(self.brain.talk()["state"], "thinking")

    def test_one_waiting_sentence_goes_out_as_typed(self) -> None:
        self.brain.ask("one")
        self.brain.ask("two")
        self.link.finish("a")
        self.brain.tick()
        self.assertTrue(self.link.sent[1]["text"].endswith("\n\nPerson asks: two"))
        self.assertNotIn("1)", self.link.sent[1]["text"])

    def test_the_sixth_is_refused_and_a_long_or_empty_one_as_ask_refuses_it(self) -> None:
        self.brain.ask("one")
        for index in range(superbrain.MAX_QUEUED):
            self.assertTrue(self.brain.ask(f"w{index}")["queued"])
        self.assertEqual(self.brain.ask("more"), {"ok": False, "why": "queue-full"})
        self.assertEqual(len(self.queued()), 5)
        self.assertEqual(self.brain.ask("x" * (superbrain.MAX_TEXT + 1)), {"ok": False, "why": "long"})
        self.assertEqual(self.brain.ask("  "), {"ok": False, "why": "empty"})

    def test_the_total_is_capped_too(self) -> None:
        self.brain.ask("one")
        for _ in range(3):
            self.assertTrue(self.brain.ask("x" * superbrain.MAX_TEXT)["queued"])
        self.assertEqual(self.brain.ask("y"), {"ok": False, "why": "queue-full"})

    def test_at_the_limit_the_words_stay_and_talk_says_why_and_they_go_out_when_it_allows(self) -> None:
        with mock.patch.object(superbrain, "limit_of", return_value=1.0):
            self.brain.ask("one")
            self.brain.ask("two")
            self.link.finish("a", credits=1.0)
            self.brain.tick()
            talk = self.brain.talk()
            self.assertEqual(len(self.link.sent), 1)
            self.assertEqual([(item["text"], item["why"]) for item in talk["messages"] if item.get("queued")], [("two", "limit")])
            self.assertEqual(talk["state"], "tired")
            self.assertEqual(self.brain.ask("three"), {"ok": True, "queued": True, "id": self.queued()[1]["id"]})  # behind the waiting ones, not around the limit
            self.assertEqual(len(self.link.sent), 1)
        self.assertEqual(self.brain.recharge(25)["ok"], True)
        self.brain.tick()
        self.assertEqual(len(self.link.sent), 2)
        self.assertTrue(self.link.sent[1]["text"].endswith("1) two\n2) three"))

    def test_with_the_host_asleep_the_words_stay_and_go_out_at_a_later_sync(self) -> None:
        self.brain.ask("one")
        self.brain.ask("two")
        self.link.finish("a")
        with mock.patch.object(self.link, "status", return_value={"ready": False}):  # the chat is read, but the host is not linked at the moment of the flush
            self.brain.tick()
            talk = self.brain.talk()
        self.assertEqual(len(self.link.sent), 1)
        self.assertEqual([(item["text"], item["why"]) for item in talk["messages"] if item.get("queued")], [("two", "asleep")])
        self.brain.tick()
        self.assertEqual(len(self.link.sent), 2)
        self.assertEqual(self.brain.load()["queued"], [])

    def test_an_error_keeps_the_words_and_is_tried_again_after_a_wait(self) -> None:
        self.brain.ask("one")
        self.brain.ask("two")
        self.link.finish("a")
        self.link.refuse = ahp.AhpError("down")
        self.brain.tick()
        talk = self.brain.talk()
        self.assertEqual([item["why"] for item in talk["messages"] if item.get("queued")], ["error"])
        self.link.refuse = None
        self.brain.tick()
        self.assertEqual(len(self.link.sent), 1)  # not at once
        self.brain.retry_at = 0.0
        self.brain.tick()
        self.assertEqual(len(self.link.sent), 2)

    def test_unqueue_takes_one_back_and_one_already_sent_is_gone(self) -> None:
        self.brain.ask("one")
        two, three = self.brain.ask("two"), self.brain.ask("three")
        self.assertEqual(self.brain.unqueue(two["id"]), {"ok": True})
        self.assertEqual([item["text"] for item in self.queued()], ["three"])
        self.assertEqual(self.brain.unqueue(two["id"]), {"ok": False, "why": "gone"})
        self.link.finish("a")
        self.brain.tick()
        self.assertEqual(self.brain.unqueue(three["id"]), {"ok": False, "why": "gone"})
        self.assertEqual(self.brain.unqueue(None), {"ok": False, "why": "gone"})

    def test_a_record_without_queued_loads_and_the_queue_survives_a_new_brain(self) -> None:
        self.brain.ask("one")
        file = superbrain.file_of(self.root)
        old = json.loads(file.read_text(encoding="utf-8"))
        del old["queued"]
        file.write_text(json.dumps(old), encoding="utf-8")
        self.assertEqual(self.brain.load()["queued"], [])
        self.brain.ask("two")
        again = superbrain.Brain(self.root, self.link, lambda: self.rows, now=lambda: self.when, threaded=False)
        self.assertEqual([item["text"] for item in again.load()["queued"]], ["two"])
        self.assertEqual(set(again.load()["queued"][0]), {"id", "text", "at"})

    def test_the_summary_while_a_turn_runs_is_busy_and_does_not_wait(self) -> None:
        self.brain.ask("one")
        self.assertEqual(self.brain.summary(), {"ok": False, "why": "busy"})
        self.assertEqual(self.brain.load()["queued"], [])

    def test_sync_alone_sends_nothing_and_tick_sends_the_queue(self) -> None:
        self.brain.ask("one")
        self.brain.ask("two")
        self.link.finish("a")
        rec = self.brain.load()
        self.assertTrue(self.brain.sync(rec))
        self.brain.talk()
        self.assertEqual((len(self.link.sent), len(rec["queued"])), (1, 1))  # noticed only: nothing went out
        self.brain.tick()
        self.assertEqual((len(self.link.sent), self.brain.load()["queued"], len(self.brain.load()["exchanges"])), (2, [], 2))

    def test_a_new_day_drops_words_that_were_never_sent_into_the_history(self) -> None:
        self.brain.ask("one")
        self.brain.ask("two")
        self.when = DAY + timedelta(days=1)
        self.assertEqual(self.brain.load()["queued"], [])
        kept = json.loads((self.root / ".harness" / "runtime" / "super-history" / "2026-11-17.json").read_text(encoding="utf-8"))
        self.assertEqual(kept["unsent"], ["two"])


class RoundTests(BrainCase):
    """1.9.6 (D11): a round reads `super.json` once, and a round that only waits on a turn that runs on backs off."""

    def looks(self) -> int:
        row = next((item for item in meter.snapshot()["rows"] if item["name"] == "fs.super"), None)
        return row["n"] if row else 0

    def setUp(self) -> None:
        super().setUp()
        meter.enable(True)
        self.addCleanup(meter.enable, False)

    def test_a_round_that_waits_on_a_running_turn_reads_the_file_once(self) -> None:
        self.brain.ask("one")  # a turn that has no end
        self.brain.tick()
        meter.enable(True)
        self.assertTrue(self.brain.tick())  # pending: the turn runs
        self.assertEqual(self.looks(), 1)
        self.assertTrue(self.brain.only_wait)

    def test_the_record_of_a_round_is_dropped_by_a_write_and_at_the_end_of_the_round(self) -> None:
        self.brain.ask("one")
        self.brain.tick()
        self.assertIsNone(self.brain.round)
        self.brain.round = self.brain.load()
        self.brain.round["day"] = "kept"
        self.assertEqual(self.brain.load_round()["day"], "kept")  # a copy of what the round read
        self.brain.save(self.brain.load())
        self.assertIsNone(self.brain.round)
        self.assertNotEqual(self.brain.load_round()["day"], "kept")

    def test_a_copy_may_be_changed_without_changing_the_round(self) -> None:
        self.brain.round = self.brain.load()
        got = self.brain.load_round()
        got["queued"].append({"id": "x", "text": "y", "at": ""})
        self.assertEqual(self.brain.round["queued"], [])

    def test_words_that_wait_are_not_only_a_turn_that_runs_on(self) -> None:
        self.brain.ask("one")
        self.brain.ask("two")  # queued behind the turn
        self.brain.tick()
        self.assertFalse(self.brain.only_wait)
        self.assertEqual(self.brain.pause_wait(), superbrain.TICK)

    def test_the_pause_grows_with_the_time_a_turn_has_run(self) -> None:
        self.assertEqual([self.brain.pause_for(waited) for waited in (0, 59.9, 60, 179, 180, 3600)], [1.5, 1.5, 5.0, 5.0, 15.0, 15.0])
        self.brain.ask("one")
        self.brain.tick()
        with mock.patch.object(superbrain.time, "monotonic", side_effect=[1000.0, 1100.0, 1300.0]):
            self.assertEqual([self.brain.pause_wait() for _ in range(3)], [1.5, 5.0, 15.0])
        self.brain.only_wait = False
        self.assertEqual((self.brain.pause_wait(), self.brain.wait_since), (superbrain.TICK, 0.0))  # anything else pending: the old pause, and the clock starts again


class RechargeTests(BrainCase):
    def test_a_recharge_lifts_todays_limit_and_talk_says_so(self) -> None:
        self.assertEqual(self.brain.recharge(25), {"ok": True, "extra": 25.0, "base": 50.0, "limit": 75.0})
        found = self.brain.talk()
        self.assertEqual((found["base"], found["extra"], found["limit"]), (50.0, 25.0, 75.0))
        self.assertEqual(self.brain.talk()["extra"], 25.0)
        self.assertEqual(self.brain.load()["recharges"][0]["amount"], 25)  # who and when
        with mock.patch.object(superbrain, "limit_of", return_value=10.0):
            self.assertEqual(self.brain.talk()["limit"], 35.0)

    def test_only_25_or_50_and_200_a_day(self) -> None:
        for bad in (0, 10, 26, 100, -25, "25", None, True, 25.5):
            self.assertEqual(self.brain.recharge(bad), {"ok": False, "why": "amount"}, bad)
        for _ in range(4):
            self.assertTrue(self.brain.recharge(50)["ok"])
        self.assertEqual(self.brain.recharge(25)["why"], "cap")
        self.assertEqual(self.brain.recharge(50)["why"], "cap")
        self.assertEqual(self.brain.talk()["extra"], 200.0)

    def test_the_cap_leaves_room_for_a_smaller_press(self) -> None:
        for _ in range(3):
            self.brain.recharge(50)
        self.assertEqual(self.brain.recharge(50)["extra"], 200.0)
        self.assertEqual(self.brain.recharge(25)["why"], "cap")

    def test_tomorrow_starts_with_no_extra_and_a_delete_of_a_day_cannot_undo_it(self) -> None:
        self.brain.ask("one")
        self.brain.recharge(50)
        self.assertEqual(self.brain.history_act(DAY.date().isoformat(), "delete"), {"ok": False, "why": "today"})
        self.assertEqual(self.brain.talk()["extra"], 50.0)
        self.assertEqual(superbrain.Brain(self.root, self.link, lambda: self.rows, now=lambda: self.when, threaded=False).talk()["extra"], 50.0)  # kept in the file
        self.when = DAY + timedelta(days=1)
        found = self.brain.talk()
        self.assertEqual((found["extra"], found["limit"], found["base"]), (0.0, 50.0, 50.0))

    def test_a_bad_extra_in_the_file_counts_as_none(self) -> None:
        for bad in ("lots", -5, 9999, None, True):
            rec = self.brain.fresh()
            rec["extra"] = bad
            self.brain.save(rec)
            self.assertEqual(self.brain.talk()["extra"], 0.0)

    def test_a_tired_brain_answers_again_after_a_recharge(self) -> None:
        with mock.patch.object(superbrain, "limit_of", return_value=1.0):
            self.brain.ask("one")
            self.link.finish("a", credits=1.0)
            self.assertEqual(self.brain.talk()["state"], "tired")
            self.assertEqual(self.brain.ask("two"), {"ok": False, "why": "limit"})
            self.brain.recharge(25)
            self.assertEqual(self.brain.talk()["state"], "idle")
            self.assertEqual(self.brain.ask("two"), {"ok": True})


class SpendTests(BrainCase):
    def test_the_events_file_is_read_from_where_it_ended_and_a_half_line_waits(self) -> None:
        self.brain.ask("one")
        self.link.finish("a", credits=None)
        self.events("sdk-1", 0.24, 0.1, partial='{"type": "session.usage_rec')
        self.assertEqual(self.brain.talk()["spent"], 0.34)
        self.events("sdk-1", 0.5)  # the cut line is now whole text no more: the file only grew
        path = self.home / "session-state" / "sdk-1" / copilot_events.FILE_NAME
        text = path.read_text(encoding="utf-8").replace('{"type": "session.usage_rec{"type"', '{"type"')
        path.write_text(text, encoding="utf-8")
        spent = self.brain.talk()["spent"]
        self.assertGreaterEqual(spent, 0.34)

    def test_the_cost_of_a_turn_that_ended_counts_even_with_no_events_file(self) -> None:
        self.brain.ask("one")
        self.link.finish("a", credits=0.24)
        self.assertEqual(self.brain.talk()["spent"], 0.24)
        self.brain.ask("two")
        self.link.finish("b", credits=0.065)
        self.assertEqual(self.brain.talk()["spent"], 0.305)

    def test_the_file_and_the_turns_are_not_added_twice(self) -> None:
        self.brain.ask("one")
        self.link.finish("a", credits=0.24)
        self.events("sdk-1", 0.24)
        self.assertEqual(self.brain.talk()["spent"], 0.24)
        self.events("sdk-1", 0.1)  # a call still running: only the file knows
        self.assertEqual(self.brain.talk()["spent"], 0.34)
        self.assertEqual(self.brain.talk()["spent"], 0.34)  # read again: no new bytes, no new credits

    def test_the_limit_is_the_policy_field_and_its_default_is_50(self) -> None:
        self.assertEqual(superbrain.limit_of(self.root), 50.0)
        for value, wanted in (({"super": {"daily_credits": 12}}, 12.0), ({"super": {"daily_credits": 0}}, 0.0), ({"super": {"daily_credits": "x"}}, 50.0), ({"super": {"daily_credits": -1}}, 50.0), ({}, 50.0)):
            with mock.patch.object(superbrain.config, "policy_or_empty", return_value=value):
                self.assertEqual(superbrain.limit_of(self.root), wanted)

    def test_the_policy_schema_takes_the_field_and_the_shipped_policy_has_it(self) -> None:
        shipped = json.loads((REPO / ".harness" / "policies" / "task.json").read_text(encoding="utf-8"))
        policy.validate_policy(shipped)
        self.assertEqual(shipped["super"]["daily_credits"], 50)
        for bad in ({"daily_credits": -1}, {"daily_credits": "x"}):
            with self.assertRaises(Exception):
                policy.validate_policy(dict(shipped, **{"super": bad}))


class TalkTests(BrainCase):
    def test_the_conversation_is_read_back_from_the_turns(self) -> None:
        self.brain.ask("what waits?")
        talk = self.brain.talk()
        self.assertEqual((talk["state"], [item["role"] for item in talk["messages"]]), ("thinking", ["you"]))
        self.link.state["activeTurn"]["responseParts"] = [{"kind": "markdown", "id": "m", "content": "Plan of task-001"}]
        growing = self.brain.talk()["messages"]
        self.assertEqual([(item["role"], item["text"]) for item in growing], [("you", "what waits?"), ("agent", "Plan of task-001")])
        self.link.finish("Plan of task-001 first.")
        talk = self.brain.talk()
        self.assertEqual(set(talk), {"state", "spent", "limit", "base", "extra", "acting", "messages", "asks", "says", "accounts", "lines", "loops", "routines", "top", "back", "power"})
        self.assertEqual([(item["id"], item["role"], item["text"]) for item in talk["messages"]], [("turn-1:you", "you", "what waits?"), ("turn-1:agent", "agent", "Plan of task-001 first.")])
        self.assertTrue(all(item["at"] for item in talk["messages"]))
        self.assertEqual((talk["state"], talk["limit"]), ("idle", 50.0))
        self.assertEqual(self.brain.talk()["messages"], talk["messages"])  # the answer is kept: the same, read again

    @staticmethod
    def parts(*said: str) -> List[Dict[str, Any]]:
        """Words, with a tool call wherever a "" stands."""
        return [{"kind": "markdown", "id": f"m{at}", "content": one} if one else {"kind": "toolCall", "toolCall": {"toolName": "view"}} for at, one in enumerate(said)]

    def test_what_it_said_on_the_way_is_apart_from_the_reply_while_it_works_and_after(self) -> None:
        self.brain.ask("why did it fail?")
        active = self.link.state["activeTurn"]
        active["responseParts"] = self.parts("I will read the record.")
        said = self.brain.talk()["messages"][1]
        self.assertEqual((said["text"], said.get("notes"), said["open"]), ("I will read the record.", None, True))  # it may be the reply: nothing has followed it yet
        active["responseParts"] = self.parts("I will read the record.", "")
        said = self.brain.talk()["messages"][1]
        self.assertEqual((said["text"], said["notes"]), ("", ["I will read the record."]))
        active["responseParts"] = self.parts("I will read the record.", "", "Two jobs hang on it.\n", "Checking both.", "", "The cause:", "a rerun.")
        said = self.brain.talk()["messages"][1]
        self.assertEqual((said["text"], said["notes"]), ("The cause:\na rerun.", ["I will read the record.", "Two jobs hang on it.\nChecking both."]))
        done = dict(active, state="complete", usage=None)
        self.link.state, self.link.busy_status = {"turns": [done], "activeTurn": None}, "idle"
        after = self.brain.talk()["messages"][1]
        self.assertEqual((after["text"], after["notes"], "open" in after), (said["text"], said["notes"], False))

    def test_words_are_seen_only_once_the_agent_gave_something(self) -> None:
        for given, seen in (([], False), ([{"kind": "error", "message": "rate limit"}], False), ([{"kind": "reasoning", "id": "r", "content": "Hm"}], True)):
            with self.subTest(given=given):
                self.assertEqual(superbrain.superroute.begun({"responseParts": given}), seen)
        self.brain.ask("why did it fail?")
        failed = dict(self.link.state["activeTurn"], state="error", usage=None, responseParts=[{"kind": "error", "message": "rate limit"}])
        self.link.state, self.link.busy_status = {"turns": [failed], "activeTurn": None}, "idle"
        self.assertNotIn("seen", self.brain.talk()["messages"][0])

    def test_a_block_with_a_form_for_the_board_and_all_after_it_belong_to_the_reply(self) -> None:
        turn = {"responseParts": self.parts("Reading.", "", "Pausing it.\n```harness\n{}\n```", "", "Done.")}
        self.assertEqual(superbrain.superroute.notes_of(turn), ["Reading."])
        self.assertEqual(superbrain.reply_of(superbrain.turn_text(turn), ["Reading."]), "Pausing it.\n```harness\n{}\n```\nDone.")
        self.assertEqual(superbrain.superroute.notes_of({"responseParts": self.parts("Only the reply.")}), [])
        self.assertEqual(superbrain.superroute.notes_of({"responseParts": self.parts("", "The reply.", "")}), [])  # a tool call after the last words: they are the reply still
        self.assertEqual(superbrain.reply_of("The person's own words.", ["Reading."]), "The person's own words.")  # a relay whose card replaced the answer

    def test_the_words_of_the_person_are_seen_when_the_agent_has_begun_on_them(self) -> None:
        self.brain.ask("one")
        self.assertNotIn("seen", self.brain.talk()["messages"][0])  # sent: the board's own copy of the chat has the turn at once, the agent has given nothing yet
        self.link.state["activeTurn"]["responseParts"] = [{"kind": "reasoning", "id": "r", "content": "Let me look."}]
        seen = self.brain.talk()["messages"][0]["seen"]
        self.assertTrue(seen)
        self.link.finish("Yes.")
        self.assertEqual(self.brain.talk()["messages"][0]["seen"], seen)  # the first time it was noticed stays
        self.brain.ask("two")
        self.link.finish("Yes.")  # begun and ended between two looks: seen then
        self.assertTrue(self.brain.talk()["messages"][2]["seen"])

    def test_an_answer_that_did_not_complete_is_marked_and_a_lost_turn_is_given_up(self) -> None:
        self.brain.ask("one")
        self.link.finish("half", end="cancelled")
        self.assertEqual(self.brain.talk()["messages"][1]["end"], "cancelled")
        self.brain.ask("two")
        self.link.state["activeTurn"] = None
        self.link.busy_status = "idle"
        self.assertEqual(self.brain.talk()["state"], "thinking")  # not given up at once
        with mock.patch.object(superbrain.time, "time", return_value=time.time() + superbrain.LOST_AFTER + 5):
            talk = self.brain.talk()
        self.assertEqual((talk["state"], talk["messages"][-1]["end"]), ("idle", "lost"))

    def test_a_file_of_another_day_or_one_that_is_broken_gives_an_empty_talk(self) -> None:
        path = self.root / ".harness" / "runtime" / "super.json"
        path.parent.mkdir(parents=True)
        path.write_text("{not json", encoding="utf-8")
        self.assertEqual(self.brain.talk()["messages"], [])
        self.assertEqual(self.brain.ask("one"), {"ok": True})


class OptionsTests(BrainCase):
    """1.9.2 (N1): the options menu of the words for the Super agent itself: the reply language, and files that are kept in the runtime folder and named to the agent by path."""

    def setUp(self) -> None:
        super().setUp()
        patch = mock.patch.dict(os.environ, {messages.ENVIRONMENT: "en"})  # the names line is the board's words: English here
        patch.start()
        messages.reset()
        self.addCleanup(messages.reset)
        self.addCleanup(patch.stop)

    def file(self, name: str = "shot.png", content: bytes = b"png-bytes", kind: str = "image/png") -> Dict[str, Any]:
        return {"name": name, "type": kind, "data": base64.b64encode(content).decode()}

    def test_the_reply_language_is_one_fixed_line_after_the_words_and_the_chat_shows_the_words_as_typed(self) -> None:
        self.assertEqual(self.brain.ask("what waits?", lang="zh"), {"ok": True})
        text = self.link.sent[-1]["text"]
        self.assertTrue(text.endswith("Person asks: what waits?\n" + superbrain.LANG_LINES["zh"]), text)
        self.assertEqual(self.brain.talk()["messages"][0]["text"], "what waits?")
        self.assertEqual(self.brain.ask("and now?", lang="en")["queued"], True)  # a turn runs: the line waits with its sentence
        self.assertEqual(self.brain.load()["queued"][0]["extra"], "\n" + superbrain.LANG_LINES["en"])
        self.link.finish("a")
        self.brain.tick()
        self.assertTrue(self.link.sent[-1]["text"].endswith("Person asks: and now?\n" + superbrain.LANG_LINES["en"]))

    def test_no_language_means_no_line_and_an_unknown_one_is_refused_before_anything_is_sent(self) -> None:
        self.assertEqual(self.brain.ask("one", lang=""), {"ok": True})
        self.assertTrue(self.link.sent[-1]["text"].endswith("Person asks: one"))
        self.link.finish("a")
        before = len(self.link.sent)
        self.assertEqual(self.brain.ask("two", lang="fr"), {"ok": False, "why": "request"})
        self.assertEqual(len(self.link.sent), before)

    def test_files_are_kept_under_the_runtime_folder_and_named_to_the_agent(self) -> None:
        self.assertEqual(self.brain.ask("what is this?", files=[self.file(), self.file("notes.txt", b"hello", "text/plain")]), {"ok": True})
        text = self.link.sent[-1]["text"]
        paths = [line for line in text.splitlines() if line.startswith("The person attached these files")]
        self.assertEqual(len(paths), 1)
        found = [part.split(" (")[0] for part in paths[0].split(": ", 1)[1].split("; ")]
        self.assertEqual(len(found), 2)
        self.assertTrue(all(path.startswith(".harness/runtime/super-files/20261117/") for path in found), found)  # a path from the board's folder, one folder a day
        self.assertEqual([(self.root / path).read_bytes() for path in found], [b"png-bytes", b"hello"])
        self.assertIn("(image/png)", paths[0])
        self.assertEqual(self.brain.talk()["messages"][0]["text"], "what is this?\nAttached: shot.png, notes.txt")  # what the chat shows: the words, then the names

    def test_only_files_are_an_ask_and_nothing_at_all_is_not(self) -> None:
        self.assertEqual(self.brain.ask("", files=[self.file()]), {"ok": True})
        self.assertEqual(self.brain.talk()["messages"][0]["text"], "Attached: shot.png")
        self.assertEqual(self.brain.ask("", files=[]), {"ok": False, "why": "empty"})
        self.assertEqual(self.brain.ask("  "), {"ok": False, "why": "empty"})

    def test_a_bad_file_is_refused_with_the_task_pages_reasons_and_nothing_is_written(self) -> None:
        many = [self.file(f"f{n}.txt", b"x", "text/plain") for n in range(11)]
        self.assertEqual(self.brain.ask("hi", files=many), {"ok": False, "why": "file-count"})
        self.assertEqual(self.brain.ask("hi", files=[{"name": "a", "data": "!!not base64!!"}]), {"ok": False, "why": "file-bad"})
        self.assertEqual(self.brain.ask("hi", files=[{"type": "text/plain", "data": "aGk="}]), {"ok": False, "why": "file-bad"})  # no name
        self.assertEqual(self.link.sent, [])
        self.assertFalse((self.root / ".harness" / "runtime" / superbrain.FILES_DIR).exists())

    def test_old_day_folders_go_and_a_folder_that_cannot_be_made_still_lets_the_words_go(self) -> None:
        old = self.root / ".harness" / "runtime" / superbrain.FILES_DIR / "20261101"
        old.mkdir(parents=True)
        (old / "x.txt").write_text("old")
        self.assertEqual(self.brain.ask("one", files=[self.file()]), {"ok": True})
        self.assertFalse(old.exists())  # more than a week old
        self.link.finish("a")
        with mock.patch.object(superbrain.Path, "mkdir", side_effect=OSError("read only")):
            self.assertEqual(self.brain.ask("two", files=[self.file()]), {"ok": True})
        self.assertNotIn("attached these files", self.link.sent[-1]["text"])  # no path to name: the words and the names still go

    def test_the_board_server_passes_the_language_and_the_files_on_and_takes_a_big_body(self) -> None:
        source = (REPO / ".harness" / "engine" / "modules" / "task" / "boardserve.py").read_text(encoding="utf-8")
        self.assertIn('board.brain.ask(data.get("text"), self.token(), data.get("picked"), data.get("redo"), data.get("lang"), data.get("files"), data.get("about"))', source)
        self.assertIn('"/api/super/send", "/api/super/ask") else MAX_EDIT_BODY', source)


class TopAndUseTests(BrainCase):
    """1.9.2 (N4, R8): what each answer used, and the model and the context of the super agent's own chat for the top of its view."""

    def setUp(self) -> None:
        super().setUp()
        self.link.models = [{"id": superbrain.MODEL_ID, "name": "Claude Haiku 5.5"}]
        self.link.limits = {superbrain.MODEL_ID: {"window": 200000, "size": 200000, "output": 8000}}

    def finish_with(self, usage: Dict[str, Any], reply: str = "ok") -> None:
        self.link.finish(reply)
        self.link.state["turns"][-1]["usage"].update(usage)

    def test_an_answer_carries_what_the_turn_used_and_a_number_the_host_did_not_give_is_left_out(self) -> None:
        self.brain.ask("one")
        self.finish_with({"inputTokens": 3100, "outputTokens": 180, "cacheReadTokens": 2600})
        answer = self.brain.talk()["messages"][1]
        self.assertEqual(answer["use"], {"in": 3100, "out": 180, "cache": 2600, "model": "claude-haiku-5.5"})
        self.assertEqual(answer["credits"], 0.24)
        self.brain.ask("two")
        self.finish_with({"outputTokens": 5})
        self.assertEqual(self.brain.talk()["messages"][3]["use"], {"out": 5, "model": "claude-haiku-5.5"})
        self.brain.ask("three")
        self.link.finish("plain")
        self.link.state["turns"][-1]["usage"] = {"inputTokens": -4, "outputTokens": "x"}
        self.assertNotIn("use", self.brain.talk()["messages"][5])  # nothing usable: no field, never a 0

    def test_the_top_has_the_model_the_window_and_the_context_of_the_chat(self) -> None:
        self.assertEqual(self.brain.talk()["top"], {"model": superbrain.MODEL_ID, "name": "Claude Haiku 5.5", "effort": None, "window": None, "context": None, "turns": 0, "switch_tokens": 70000})  # no chat yet: an empty ring
        self.brain.ask("one")
        self.finish_with({"inputTokens": 127000, "outputTokens": 1000})
        top = self.brain.talk()["top"]
        self.assertEqual((top["model"], top["name"], top["window"], top["turns"]), (superbrain.MODEL_ID, "Claude Haiku 5.5", 192000, 1))  # 1.9.6 D14: no size named, the output limit (8000) is kept out of the window
        self.assertEqual({k: top["context"][k] for k in ("used", "window", "percent")}, {"used": 128000, "window": 80000, "percent": 160.0})  # 1.9.20: the share of the line at which the chat is compacted (80,000), not of the window
        self.link.state["turns"][-1]["usage"]["contextUsage"] = {"tokenLimit": 1000000}  # the host's own window wins
        self.assertEqual((self.brain.talk()["top"]["window"], self.brain.talk()["top"]["context"]["window"]), (1000000, 80000))  # the window is on the model mark; the ring keeps the line

    def test_the_thinking_level_the_chat_was_asked_for_is_said_and_a_missing_window_is_an_empty_ring(self) -> None:
        self.brain.ask("one")
        self.finish_with({"inputTokens": 10, "outputTokens": 5})
        self.link.state["turns"][-1]["message"] = {"text": "x", "model": {"id": superbrain.MODEL_ID, "config": {"thinkingLevel": "low"}}}
        self.assertEqual(self.brain.talk()["top"]["effort"], "low")
        self.link.limits = {}
        self.link.state["turns"][-1]["usage"].pop("contextUsage", None)
        top = self.brain.talk()["top"]
        self.assertEqual((top["context"], top["window"]), (None, None))  # unknown, shown empty, never 0

    def test_a_link_without_models_or_limits_gives_the_model_id_and_never_raises(self) -> None:
        del self.link.models, self.link.limits
        self.brain.ask("one")
        self.link.finish("ok")
        top = self.brain.talk()["top"]
        self.assertEqual((top["model"], top["name"], top["context"]), (superbrain.MODEL_ID, "", None))


class HistoryTests(BrainCase):
    def roll(self) -> str:
        """Talk once, then let the day end: returns the day that ended."""
        self.brain.ask("what waits?")
        self.link.finish("Plan of task-001 first.")
        self.brain.talk()
        day = self.when.date().isoformat()
        self.when = self.when + timedelta(days=1)
        return day

    def test_a_day_that_ended_is_kept_and_read_back_and_today_starts_empty(self) -> None:
        day = self.roll()
        self.assertEqual(self.brain.talk()["messages"], [])
        stored = json.loads((self.root / ".harness" / "runtime" / "super.json").read_text(encoding="utf-8"))
        self.assertEqual((stored["day"], stored["exchanges"]), (self.when.date().isoformat(), []))
        self.assertEqual(self.brain.history(), {"days": [{"day": day, "turns": 1, "spent": 0.24, "archived": False}]})
        found = self.brain.history_day(day)
        self.assertEqual((found["ok"], found["archived"], found["spent"]), (True, False, 0.24))
        self.assertEqual([(item["role"], item["text"]) for item in found["messages"]], [("you", "what waits?"), ("agent", "Plan of task-001 first.")])
        self.assertEqual(self.brain.history()["days"][0]["day"], day)  # read again: still one day, not kept twice

    def test_what_a_task_said_is_kept_once_and_read_back_on_the_next_day(self) -> None:
        say = {"id": "job1|stopped|t0", "task": "job1", "why": "stopped", "text": "Where did the import go?", "at": "2026-11-24T10:00:00Z"}
        self.brain.note_says([say, {"id": "", "task": "job1", "why": "stopped", "text": "x", "at": ""}, {"id": "y", "task": "job1", "why": "stopped", "text": "", "at": ""}])  # no id, no words: not kept
        self.brain.note_says([say])  # the same wait again: kept once
        drawn = lambda text: dict(say, text=text, blocks=[{"t": "p", "spans": [{"t": "text", "v": text}]}])  # noqa: E731 - the talk sends the words with their markdown tree
        self.assertEqual(self.brain.talk()["says"], [drawn(say["text"])])
        self.brain.note_says([dict(say, text="changed")])  # 1.8.47: the same wait with new words (the link caught up on the turn): the words change, the entry stays one
        self.assertEqual(self.brain.talk()["says"], [drawn("changed")])
        self.brain.note_says([say])
        day = self.when.date().isoformat()
        self.when = self.when + timedelta(days=1)
        self.assertEqual(self.brain.talk()["says"], [])
        self.assertEqual(self.brain.history(), {"days": [{"day": day, "turns": 1, "spent": 0, "archived": False}]})  # a day with only a task's words is kept
        self.assertEqual(self.brain.history_day(day)["says"], [drawn(say["text"])])

    def test_a_day_keeps_its_newest_says(self) -> None:
        self.brain.note_says([{"id": f"w{n}", "task": "job1", "why": "stopped", "text": "t", "at": ""} for n in range(superroute.MAX_SAYS + 5)])
        found = self.brain.talk()["says"]
        self.assertEqual((len(found), found[0]["id"]), (superroute.MAX_SAYS, "w5"))

    def test_a_day_with_nothing_said_is_not_kept(self) -> None:
        self.brain.talk()
        self.when = self.when + timedelta(days=1)
        self.assertEqual(self.brain.history(), {"days": []})

    def test_archive_restore_and_delete(self) -> None:
        day = self.roll()
        self.assertEqual(self.brain.history_act(day, "archive"), {"ok": True})
        self.assertEqual(self.brain.history()["days"][0]["archived"], True)
        self.assertTrue(self.brain.history_day(day)["archived"])
        self.assertEqual(self.brain.history_act(day, "restore"), {"ok": True})
        self.assertEqual(self.brain.history()["days"][0]["archived"], False)
        self.assertEqual(self.brain.history_act(day, "archive"), {"ok": True})
        self.assertEqual(self.brain.history_act(day, "delete"), {"ok": True})  # an archived day can be deleted too
        self.assertEqual(self.brain.history(), {"days": []})
        self.assertEqual(self.brain.history_day(day), {"ok": False, "why": "missing"})
        self.assertEqual(self.brain.history_act(day, "delete"), {"ok": False, "why": "missing"})

    def test_today_a_bad_day_or_a_bad_action_is_refused_and_a_broken_file_is_left_out(self) -> None:
        day = self.roll()
        today = self.when.date().isoformat()
        self.assertEqual(self.brain.history_act(today, "delete"), {"ok": False, "why": "today"})  # its record holds the spend of the day
        self.assertEqual(self.brain.history_act(day, "burn"), {"ok": False, "why": "action"})
        for bad in ("../super", "", None, "2026-1-1"):
            self.assertEqual(self.brain.history_day(bad), {"ok": False, "why": "missing"})
            self.assertEqual(self.brain.history_act(bad, "delete"), {"ok": False, "why": "missing"})
        (superbrain.history_dir(self.root) / "2020-01-01.json").write_text("{not json", encoding="utf-8")
        self.assertEqual([one["day"] for one in self.brain.history()["days"]], [day])


class FilesTests(unittest.TestCase):
    def test_the_mark_is_the_one_the_gate_knows_and_the_agent_has_only_read_tools(self) -> None:
        self.assertEqual(superbrain.MARKER, superagent.MARKER)
        text = (REPO / ".github" / "agents" / "super.agent.md").read_text(encoding="utf-8")
        head = text.split("---")[1]
        self.assertIn("name: super", head)
        self.assertIn("user-invocable: false", head)
        self.assertIn("agents: []", head)
        self.assertIn("tools: ['read', 'search']", head)
        self.assertIn("Haiku 5.5", head)


class PickWordsTests(BrainCase):
    """Review 2026-11-29 (B1): a candidate button sent the agent's own `ref` as the person's words when nothing was typed; a pick counts only with words the person typed before."""

    def test_a_pick_with_words_never_typed_is_dropped(self) -> None:
        calls: List[Any] = []
        self.brain = superbrain.Brain(self.root, self.link, lambda: self.rows, now=lambda: self.when, threaded=False, run=lambda *args: calls.append(args) or [])
        self.brain.ask("stop all", token="tok", picked={"ref": "stop all", "task": "task-001"})
        self.link.finish("ok")
        self.brain.tick()
        self.assertEqual([call[4] for call in calls], [None])


class QueuePaceTests(BrainCase):
    """GOAL item 9 (review 2026-11-29): words queued while a turn runs go out within 0.5 s of its end, so the loop looks every TICK_QUEUED while words wait."""

    def test_the_loop_looks_often_only_while_words_wait(self) -> None:
        self.assertLessEqual(superbrain.TICK_QUEUED, 0.5)
        self.assertFalse(self.brain.queued_now())
        self.brain.ask("one")
        self.brain.ask("two")  # the first turn runs: queued
        self.assertTrue(self.brain.queued_now())
        self.link.finish("a")
        self.brain.tick()
        self.assertFalse(self.brain.queued_now())


class SentTextTests(unittest.TestCase):
    """A send the board pressed shows the text that went (`did` result `sent`), not one composed again when the page asks (real run 2026-11-29: the task had waited for an answer, so the
    person's own words went; later the task worked and the card showed a template text that never went)."""

    def test_the_sent_text_of_a_result_is_the_text_of_the_proposal_and_a_bad_one_is_dropped(self) -> None:
        kept = superbrain.results_of([{"n": 0, "verdict": "do", "status": "done", "sent": "yes, write a small SQL example"}, {"n": 1, "sent": 5}, {"n": 2, "sent": "x" * (superact.MAX_SEND + 1)}])
        self.assertEqual([one.get("sent") for one in kept], ["yes, write a small SQL example", None, None])


NAME = "task-002-" + "n" * 40  # a task of `many(4)`


class RelayTests(BrainCase):
    """`@task words`: the super agent is asked to pass the words on; the answer always ends in a card for that task, which only the person presses. The stop key and the withdraw of the newest words."""

    def test_a_relay_names_its_task_in_the_request_and_in_the_messages(self) -> None:
        self.assertEqual(self.brain.ask("run the nightly load again", about=NAME), {"ok": True})
        sent = self.link.sent[-1]["text"]
        self.assertTrue(sent.endswith(superbrain.RELAY_ASK.format(task=NAME, kind="send") + "run the nightly load again"))
        self.assertNotIn("Person asks:", sent)
        item = self.brain.load()["exchanges"][-1]
        self.assertEqual((item["about"], item["words"], item["you"]), (NAME, "run the nightly load again", "@" + NAME + " run the nightly load again"))
        you = self.brain.talk()["messages"][0]
        self.assertEqual((you["text"], you["about"], you["open"]), ("@" + NAME + " run the nightly load again", NAME, True))

    def test_a_name_that_is_no_task_is_a_plain_question(self) -> None:
        for about in ("no-such-task", "", 7, "x" * 300):
            self.brain.ask("hello", about=about)
            self.assertIn("Person asks: hello", self.link.sent[-1]["text"])
            self.assertNotIn("about", self.brain.load()["exchanges"][-1])
            self.link.finish("Hi.")

    def test_an_answer_with_no_card_gets_one_with_the_person_s_own_words(self) -> None:
        self.brain.ask("run it again", about=NAME)
        self.link.finish("I will pass it on.")
        agent = self.brain.talk()["messages"][-1]
        self.assertEqual(agent["text"], "I will pass it on.")
        self.assertEqual([(one["kind"], one["task"], one["text"]) for one in agent["proposals"]], [("send", NAME, "run it again")])

    def test_the_agent_s_own_card_for_the_task_is_kept(self) -> None:
        self.brain.ask("run it again", about=NAME)
        self.link.finish('Ok.\n<harness-proposals>\n[{"kind": "send", "task": "%s", "text": "Please run the nightly load once more."}]\n</harness-proposals>' % NAME)
        agent = self.brain.talk()["messages"][-1]
        self.assertEqual([(one["kind"], one["task"], one["text"]) for one in agent["proposals"]], [("send", NAME, "Please run the nightly load once more.")])

    def test_a_relay_is_never_run_as_the_person_s_own_ask(self) -> None:
        calls: List[tuple] = []
        brain = superbrain.Brain(self.root, self.link, lambda: self.rows, now=lambda: self.when, run=lambda *args: calls.append(args) or [], threaded=False)
        brain.ask("run it again", token="tok", about=NAME)
        self.link.finish("Ok.")
        brain.tick()
        self.assertEqual([(args[1], args[2]) for args in calls], [("relay", "run it again")])  # not `ask`: `superexec.guard` makes every proposal of it a card

    def test_a_queued_relay_is_a_turn_of_its_own(self) -> None:
        self.brain.ask("first")
        self.assertTrue(self.brain.ask("run it again", about=NAME)["queued"])
        self.assertTrue(self.brain.ask("and then")["queued"])
        self.link.finish("One.")
        self.brain.tick()
        self.assertTrue(self.link.sent[-1]["text"].endswith(superbrain.RELAY_ASK.format(task=NAME, kind="send") + "run it again"))
        self.assertEqual(self.brain.load()["exchanges"][-1]["about"], NAME)
        self.assertEqual(len(self.brain.load()["queued"]), 1)

    def test_stop_ends_the_answer_that_is_being_written(self) -> None:
        self.assertEqual(self.brain.halt(), {"ok": False, "why": "gone"})  # nothing runs
        self.brain.ask("a long question")
        self.assertEqual(self.brain.halt(), {"ok": True})
        self.assertEqual(self.link.stops, 1)
        agent = self.brain.talk()["messages"][-1]
        self.assertEqual((agent["role"], agent["end"], agent["text"]), ("agent", "cancelled", ""))
        self.assertEqual(self.brain.halt(), {"ok": False, "why": "gone"})  # answered (stopped) already

    def test_withdraw_takes_the_newest_words_back(self) -> None:
        self.brain.ask("first")
        self.link.finish("One.")
        self.brain.ask("run it again", about=NAME)
        self.assertEqual(self.brain.halt(True), {"ok": True, "text": "@" + NAME + " run it again"})
        self.assertEqual([one["text"] for one in self.brain.talk()["messages"]], ["first", "One."])
        self.assertEqual(self.brain.halt(True), {"ok": False, "why": "gone"})  # the one before it has its answer
        self.assertEqual(self.brain.ask("again"), {"ok": True})  # the chat takes words again

    def test_talk_says_whether_the_newest_words_can_be_taken_back(self) -> None:  # 1.9.27: the page shows the key by this, not by "thinking" alone (staff mode also thinks for a reading)
        self.assertIs(self.brain.talk()["back"], False)
        self.brain.ask("first")
        self.assertIs(self.brain.talk()["back"], True)
        self.link.finish("One.")
        self.assertIs(self.brain.talk()["back"], False)

    def test_a_host_that_is_away_refuses_the_stop(self) -> None:
        self.brain.ask("a question")
        with mock.patch.object(self.link, "super_stop", side_effect=vslink.Refused("not-ready")):
            self.assertEqual(self.brain.halt(), {"ok": False, "why": "asleep"})
            self.assertEqual(self.brain.halt(True), {"ok": False, "why": "asleep"})
        self.assertEqual(len(self.brain.talk()["messages"]), 1)

    def test_an_answer_says_how_long_it_took(self) -> None:
        self.brain.ask("a question")
        self.link.finish("An answer.")
        agent = self.brain.talk()["messages"][-1]
        self.assertTrue(0 <= agent["took"] < 60)
        self.assertEqual(agent["began"], self.brain.talk()["messages"][0]["at"])


class RunTests(BrainCase):
    """`tick()` carries out what the person's words asked (`run`), outside the lock, and only then sends the queued words."""

    PLAN = '\n<harness-proposals>\n[{"kind": "action", "action": "pause", "task": "%s"}, {"kind": "action", "action": "stop", "task": "%s"}]\n</harness-proposals>'

    def make(self, run: Any, threaded: bool = False) -> superbrain.Brain:
        self.calls: List[tuple] = []
        self.brain = superbrain.Brain(self.root, self.link, lambda: self.rows, now=lambda: self.when, run=run, threaded=threaded)
        return self.brain

    def recorder(self, results: Optional[List[Dict[str, Any]]] = None) -> Any:
        def run(*args: Any) -> Any:
            self.calls.append(args)
            return results if results is not None else []
        return run

    def result(self, n: int, verdict: str = "do", status: str = "done", **more: Any) -> Dict[str, Any]:
        return {"n": n, "cid": f"c-{n:016x}", "kind": "action", "task": "task-001", "action": "pause", "verdict": verdict, "why": "", "status": status, "said": "ok", "at": "2026-11-17T09:31:00Z", **more}

    def test_a_turn_that_ended_is_run_once_with_the_words_the_answer_the_pick_and_the_token(self) -> None:
        self.make(self.recorder())
        pick = {"ref": "wi:7", "task": "task-001"}
        self.brain.ask("pause task-001", token="tok-AAA")  # the person typed these words: a later pick may carry them
        self.link.finish("Which one?")
        self.brain.tick()
        self.calls.clear()
        self.brain.ask("pause task-001", token="tok-AAA", picked=pick)
        self.brain.tick()
        self.assertEqual(self.calls, [])  # the turn still runs
        self.link.finish("Done.")
        self.brain.tick()
        self.assertEqual(self.calls, [("turn-2", "ask", "pause task-001", "Done.", pick, "tok-AAA")])
        self.brain.tick()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.brain.load()["exchanges"][0]["did"], [])
        again = self.make(self.recorder())  # a restart: what has `did` is not run again
        again.tick()
        self.assertEqual(self.calls, [])

    def test_a_turn_with_no_known_token_is_run_with_none_and_so_is_one_that_ended_while_the_board_was_down(self) -> None:
        self.make(self.recorder())
        self.brain.ask("hello")
        self.link.finish("Hi.")
        self.brain.tick()
        self.assertEqual([call[5] for call in self.calls], [None])
        self.brain.ask("again", token="tok-BBB")
        first = self.make(self.recorder())  # the board stops; the turn ends while it is down
        self.link.finish("Ok.")
        later = self.make(self.recorder())
        later.tick()
        self.assertEqual([(call[0], call[5]) for call in self.calls], [("turn-2", None)])
        self.assertIsNot(first, later)

    def test_a_turn_noticed_but_not_carried_out_before_a_stop_is_run_after_the_restart(self) -> None:
        self.make(self.recorder())
        self.brain.ask("hello", token="tok-CCC")
        self.link.finish("Hi.")
        rec = self.brain.load()
        self.brain.sync(rec)
        self.brain.save(rec)  # noticed and saved; the board stops before `tick`
        self.make(self.recorder()).tick()
        self.assertEqual([(call[0], call[5]) for call in self.calls], [("turn-1", None)])

    def test_words_typed_after_a_turn_ended_and_before_it_is_carried_out_wait_for_it(self) -> None:
        self.make(self.recorder())
        self.brain.ask("pause task-001", token="tok-DDD")
        self.link.finish("Done.")
        self.assertEqual(self.brain.ask("and now resume task-001", token="tok-DDD").get("queued"), True)  # the turn ended, the board has not done what it asked yet
        self.assertEqual((len(self.link.sent), self.calls), (1, []))
        self.assertEqual(self.brain.talk()["state"], "thinking")
        self.brain.tick()
        self.assertEqual([call[0] for call in self.calls], ["turn-1"])
        self.assertEqual(len(self.link.sent), 2)  # carried out first, then the words went out
        self.assertIn("and now resume task-001", self.link.sent[1]["text"])

    def test_a_turn_this_board_did_not_send_gets_no_token_even_when_someone_typed_since(self) -> None:
        self.make(self.recorder())
        self.brain.ask("pause task-001", token="tok-OLD")
        later = self.make(self.recorder())  # the board stops while the turn runs, and starts again
        self.link.finish("Done.")
        self.assertEqual(later.ask("stop task-002", token="tok-NEW").get("queued"), True)
        later.tick()
        self.assertEqual([(call[0], call[5]) for call in self.calls], [("turn-1", None)])  # words typed before the stop are not pressed with a later pairing
        self.link.finish("Ok.")
        later.tick()
        self.assertEqual([(call[0], call[5]) for call in self.calls], [("turn-1", None), ("turn-2", "tok-NEW")])

    def test_each_turn_is_run_with_the_token_known_when_it_was_sent(self) -> None:
        self.make(self.recorder())
        self.brain.ask("pause task-001", token="tok-ONE")
        self.assertEqual(self.brain.ask("stop task-002", token="tok-TWO").get("queued"), True)  # another browser types while the first turn runs
        self.link.finish("Done.")
        self.brain.tick()
        self.link.finish("Ok.")
        self.brain.tick()
        self.assertEqual([(call[0], call[5]) for call in self.calls], [("turn-1", "tok-ONE"), ("turn-2", "tok-TWO")])
        self.assertEqual(self.brain.tokens, {})

    def test_a_summary_turn_is_not_run(self) -> None:
        self.make(self.recorder())
        self.brain.summary()
        self.link.finish("Nothing waits.")
        self.brain.tick()
        self.assertEqual(self.calls, [])
        self.assertNotIn("did", self.brain.load()["exchanges"][0])

    def test_with_no_run_nothing_is_carried_out_and_no_did_is_kept(self) -> None:
        self.brain.ask("hello")
        self.link.finish("Hi.")
        self.brain.tick()
        self.assertNotIn("did", self.brain.load()["exchanges"][0])
        self.assertNotIn("act", self.brain.load()["exchanges"][0])

    def test_while_run_works_the_lock_is_free_words_queue_and_the_results_are_kept_before_they_go_out(self) -> None:
        inside, release = threading.Event(), threading.Event()

        def run(*args: Any) -> Any:
            inside.set()
            release.wait(10)
            return [self.result(0)]

        self.make(run)
        self.brain.ask("pause task-001")
        self.link.finish("Done.")
        on_disk: List[Any] = []
        real = self.link.super_send

        def spy(plan: Dict[str, Any], text: str) -> Dict[str, Any]:
            on_disk.append(self.brain.load()["exchanges"][0].get("did"))  # what the file holds when the next turn goes to the host
            return real(plan, text)

        self.link.super_send = spy  # type: ignore[method-assign]
        worker = threading.Thread(target=self.brain.tick, daemon=True)
        worker.start()
        self.assertTrue(inside.wait(10))
        got: Dict[str, Any] = {}
        reader = threading.Thread(target=lambda: got.update(self.brain.talk()), daemon=True)
        reader.start()
        reader.join(5)
        self.assertFalse(reader.is_alive())  # the lock is free
        self.assertTrue(got["acting"])
        self.assertEqual(got["state"], "thinking")
        queued = self.brain.ask("and task-002")
        self.assertEqual(queued["queued"], True)
        self.assertEqual(len(self.link.sent), 1)
        release.set()
        worker.join(10)
        self.assertFalse(worker.is_alive())
        self.assertEqual(len(self.link.sent), 2)
        self.assertEqual([item["verdict"] for item in on_disk[0]], ["do"])  # the results were kept first
        self.assertFalse(self.brain.talk()["acting"])

    def test_talk_shows_auto_why_and_did_on_the_proposals_by_position_and_nothing_without_results(self) -> None:
        self.make(self.recorder([self.result(0), self.result(1, "card", "", why="needs-word", said="")]))
        self.brain.ask("pause task-001")
        self.link.finish("Done." + self.PLAN % ("task-001", "task-002"))
        before = self.brain.talk()["messages"][1]["proposals"]
        self.assertTrue(all("auto" not in one and "did" not in one for one in before))
        self.brain.tick()
        proposals = self.brain.talk()["messages"][1]["proposals"]
        self.assertEqual(len(proposals), 2)
        self.assertEqual((proposals[0]["auto"], proposals[0]["did"]), ("do", {"status": "done", "said": "ok", "at": "2026-11-17T09:31:00Z", "cid": "c-0000000000000000", "undo": {"can": "none", "due": "", "via": ""}}))
        self.assertEqual((proposals[1]["ok"], proposals[1]["auto"], proposals[1]["why"], "did" in proposals[1]), (False, "card", "unknown", False))  # 2026-12-08: the check's own reason (task-002 is no row) stays; the board's reason is only for an ok proposal

    def test_a_turn_with_no_results_yet_has_none_of_the_keys(self) -> None:
        self.make(self.recorder())
        self.brain.ask("pause task-001")
        self.link.finish("Done." + self.PLAN % ("task-001", "task-002"))
        for one in self.brain.talk()["messages"][1]["proposals"]:
            self.assertFalse({"auto", "did"} & set(one))

    def test_the_token_is_in_no_file_and_not_in_talk(self) -> None:
        secret = "tok-SECRET-123456"
        self.make(self.recorder([self.result(0)]))
        self.brain.ask("one", token=secret)
        self.brain.ask("two", token=secret)
        self.link.finish("a")
        self.brain.tick()
        self.link.finish("b")
        self.brain.tick()
        self.assertEqual(self.brain.pairing, secret)
        self.assertNotIn(secret, json.dumps(self.brain.talk()))
        self.assertNotIn(secret, json.dumps(self.brain.history()))
        found = [str(path) for path in self.root.rglob("*") if path.is_file() and secret.encode() in path.read_bytes()]
        self.assertEqual(found, [])

    def test_picked_survives_the_queue_and_a_malformed_one_is_dropped(self) -> None:
        self.make(self.recorder())
        self.brain.ask("two")  # typed once before: a pick may carry these words
        self.link.finish("Which one?")
        self.brain.tick()
        self.brain.ask("one")
        pick = {"ref": "wi:7", "task": "task-002", "extra": "dropped"}
        self.brain.ask("two", picked=pick)
        self.assertEqual(self.brain.load()["queued"][0]["picked"], {"ref": "wi:7", "task": "task-002"})
        self.link.finish("a")
        self.brain.tick()
        self.link.finish("b")
        self.brain.tick()
        self.assertEqual(self.calls[2][4], {"ref": "wi:7", "task": "task-002"})  # turn 1 typed "two", turn 2 "one", turn 3 the pick
        self.assertEqual(self.brain.load()["exchanges"][2]["picked"], {"ref": "wi:7", "task": "task-002"})
        for bad in ("x", {"ref": "", "task": "t"}, {"ref": "r" * 81, "task": "t"}, {"ref": 1, "task": "t"}, {"ref": "r"}, None, ["wi:1", "t"]):
            self.assertIsNone(superbrain.picked_of(bad))
        self.brain.ask("three", picked={"ref": "r", "task": 5})
        self.assertNotIn("picked", self.brain.load()["exchanges"][-1])
        self.assertEqual(self.calls[0][4], None)

    def test_a_run_that_raises_or_returns_junk_gives_an_empty_did_and_the_queue_still_goes_out(self) -> None:
        def boom(*args: Any) -> Any:
            raise RuntimeError("down")

        for run in (boom, lambda *args: "junk", lambda *args: [1, 2], lambda *args: None):
            self.setUp()
            self.make(run)
            self.brain.ask("one")
            self.brain.ask("two")
            self.link.finish("a")
            self.brain.tick()
            self.assertEqual(self.brain.load()["exchanges"][0]["did"], [])
            self.assertEqual(len(self.link.sent), 2)
            self.assertFalse(self.brain.acting)

    def test_the_results_are_bounded_and_said_is_cut(self) -> None:
        self.make(self.recorder([self.result(index, said="x" * 900, junk="no") for index in range(60)]))
        self.brain.ask("one")
        self.link.finish("a")
        self.brain.tick()
        did = self.brain.load()["exchanges"][0]["did"]
        self.assertEqual(len(did), superbrain.DID_MAX)
        self.assertEqual(len(did[0]["said"]), 300)
        self.assertNotIn("junk", did[0])

    def test_with_a_thread_a_turn_is_carried_out_with_no_page_open_and_stop_ends_it(self) -> None:
        done = threading.Event()

        def run(*args: Any) -> Any:
            self.calls.append(args)
            done.set()
            return [self.result(0)]

        brain = self.make(run, threaded=True)
        self.addCleanup(brain.stop)
        self.assertIsNone(brain.thread)  # lazy
        brain.ask("pause task-001", token="tok-T")
        self.assertIsNotNone(brain.thread)
        self.assertTrue(brain.thread.daemon)
        self.link.finish("Done.")
        self.assertTrue(done.wait(10))  # no `talk()` call: the thread noticed the turn
        self.assertEqual(self.calls[0][0], "turn-1")
        thread = brain.thread
        brain.stop()
        self.assertFalse(thread.is_alive())


class RouteTests(ServeCase):
    def test_the_routes_need_their_checks_and_ask_needs_a_paired_browser(self) -> None:
        for path in ("/api/super/ask", "/api/super/talk"):
            self.assertEqual(self.request("POST", path, {}, header=False)[0], 403)
            self.assertEqual(self.request("POST", path, {}, origin="https://evil.example")[0], 403)
            self.assertEqual(self.request("POST", path, {}, host="evil.example:80")[0], 403)
        self.assertEqual(self.request("POST", "/api/super/ask", {"kind": "summary"})[0], 403)  # no cookie
        status, data, _ = self.request("POST", "/api/super/talk", {})
        self.assertEqual(status, 200)
        self.assertEqual((data["state"], data["messages"], data["limit"], data["spent"]), ("asleep", [], 50.0, 0.0))

    def test_ask_passes_the_token_of_the_paired_browser_and_the_pick(self) -> None:
        cookie = self.pair()
        pick = {"ref": "wi:3", "task": "task-001"}
        with mock.patch.object(superbrain.Brain, "ask", return_value={"ok": True}) as spy:
            self.assertEqual(self.request("POST", "/api/super/ask", {"text": "hi", "picked": pick}, cookie=cookie)[1]["ok"], True)
            self.assertEqual(self.request("POST", "/api/super/ask", {"text": "hi"})[0], 403)  # no cookie: not asked
        self.assertEqual(spy.call_count, 1)
        self.assertEqual(spy.call_args[0], ("hi", cookie.split("=", 1)[1], pick, None, None, None, None))  # 1.9.2 (N1): the reply language and the files of the options menu follow

    def test_stop_needs_a_paired_browser_and_says_whether_it_is_a_withdraw(self) -> None:
        cookie = self.pair()
        with mock.patch.object(superbrain.Brain, "halt", return_value={"ok": True}) as spy:
            self.assertEqual(self.request("POST", "/api/super/stop", {})[0], 403)  # no cookie: an agent's request stops nothing
            self.assertEqual(self.request("POST", "/api/super/stop", {}, header=False)[0], 403)
            self.assertEqual(self.request("POST", "/api/super/stop", {}, cookie=cookie)[1]["ok"], True)
            self.request("POST", "/api/super/stop", {"withdraw": True}, cookie=cookie)
            self.request("POST", "/api/super/stop", {"withdraw": "yes"}, cookie=cookie)
        self.assertEqual([call[0] for call in spy.call_args_list], [(False,), (True,), (False,)])

    def test_guardon_for_the_super_chat_turns_the_extension_on_and_sends_the_words_that_wait(self) -> None:
        cookie = self.pair()
        with mock.patch.object(vslink.VsLink, "guard_on", return_value={"guard": "on"}) as turned, mock.patch.object(superbrain.Brain, "retry_now", return_value=True) as sent:
            self.assertEqual(self.request("POST", "/api/guardon", {"task": vslink.SUPER_KEY})[0], 403)  # no cookie: an agent's request does nothing
            status, data, _ = self.request("POST", "/api/guardon", {"task": vslink.SUPER_KEY}, cookie=cookie)
            self.assertEqual((status, data["result"]), (200, {"guard": "on", "sent": True}))
            self.assertEqual(turned.call_args[0], (vslink.SUPER_KEY, True))
            self.request("POST", "/api/guardon", {"task": vslink.SUPER_KEY, "check": True}, cookie=cookie)
            self.assertEqual(turned.call_args[0], (vslink.SUPER_KEY, False))  # Check again: nothing is set in the host
        self.assertEqual(sent.call_count, 2)
        with mock.patch.object(vslink.VsLink, "guard_on", side_effect=vslink.Refused("unguarded")):
            status, data, _ = self.request("POST", "/api/guardon", {"task": vslink.SUPER_KEY}, cookie=cookie)
        self.assertEqual(status, 409)

    def test_the_recharge_needs_a_paired_browser_and_takes_25_or_50(self) -> None:
        path = "/api/super/recharge"
        self.assertEqual(self.request("POST", path, {"amount": 25}, header=False)[0], 403)
        self.assertEqual(self.request("POST", path, {"amount": 25}, origin="https://evil.example")[0], 403)
        status, data, _ = self.request("POST", path, {"amount": 25})
        self.assertEqual((status, data.get("unpaired")), (403, True))  # no cookie: an agent's request
        self.assertEqual(self.request("POST", "/api/super/talk", {})[1]["extra"], 0.0)
        cookie = self.pair()
        inside = "Mozilla/5.0 Electron/30 Code/1.100 Safari/537.36"
        self.assertEqual(self.request("POST", path, {"amount": 25}, cookie=cookie, agent=inside)[0], 403)  # a browser inside the editor is never paired
        self.assertEqual(self.request("POST", path, {"amount": 25}, cookie=cookie)[1], {"ok": True, "extra": 25.0, "base": 50.0, "limit": 75.0, "language": "zh"})
        refused = self.request("POST", path, {"amount": 30}, cookie=cookie)[1]
        self.assertEqual((refused["ok"], refused["why"], bool(refused["reason"])), (False, "amount", True))
        talk = self.request("POST", "/api/super/talk", {})[1]
        self.assertEqual((talk["base"], talk["extra"], talk["limit"]), (50.0, 25.0, 75.0))

    def test_the_history_is_a_read_and_its_actions_need_a_paired_browser(self) -> None:
        for path in ("/api/super/history", "/api/super/history/act"):
            self.assertEqual(self.request("POST", path, {}, header=False)[0], 403)
            self.assertEqual(self.request("POST", path, {}, origin="https://evil.example")[0], 403)
        status, data, _ = self.request("POST", "/api/super/history", {})
        self.assertEqual((status, data["days"]), (200, []))
        self.assertEqual(self.request("POST", "/api/super/history", {"day": "2026-01-01"})[1]["why"], "missing")
        self.assertEqual(self.request("POST", "/api/super/history/act", {"day": "2026-01-01", "action": "delete"})[0], 403)  # no cookie
        found = self.request("POST", "/api/super/history/act", {"day": "2026-01-01", "action": "delete"}, cookie=self.pair())[1]
        self.assertEqual((found["ok"], found["why"]), (False, "missing"))

    def test_with_no_link_to_vs_code_the_answer_is_asleep(self) -> None:
        cookie = self.pair()
        def ask(body: Dict[str, Any]) -> Dict[str, Any]:
            found = self.request("POST", "/api/super/ask", body, cookie=cookie)[1]
            return {key: found[key] for key in ("ok", "why") if key in found}  # the server adds `language` to every answer

        self.assertEqual(ask({"text": "hi"}), {"ok": False, "why": "asleep"})
        self.assertEqual(ask({"kind": "summary"}), {"ok": False, "why": "asleep"})
        self.assertEqual(ask({"text": ""}), {"ok": False, "why": "empty"})


class HostRouteTests(ServeCase):
    """The board with a real link and a fake host: a chat is made with the agent, a turn is sent, and the reply comes back through the route."""

    def make_link(self) -> Any:
        self.chat = "ahp-chat:/super"
        made: List[str] = []  # the sessions in the order they were made: the first is the super chat's, a later one has its own chat (1.9.20: the standby)

        def subscribe(params: Dict[str, Any]) -> Dict[str, Any]:
            channel = params["channel"]
            if channel == self.chat or channel.startswith("ahp-chat:/other-"):
                return {"snapshot": {"state": {"status": 1, "turns": [], "activeTurn": None}}}
            if channel.startswith("ahp-session:/"):
                if channel not in made:
                    made.append(channel)
                return {"snapshot": {"state": {"defaultChat": self.chat if made.index(channel) == 0 else f"ahp-chat:/other-{made.index(channel)}"}}}
            return {"snapshot": {"state": {}}}

        self.host = FakeHost({"initialize": {}, "listSessions": {"items": []}, "createSession": {}, "subscribe": subscribe, "unsubscribe": None})
        self.addCleanup(self.host.close)

        def opener() -> ahp.Connection:
            link = ahp.Connection(self.host.transport(), TOKEN)
            link.upgrade()
            link.hello()
            return link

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

    def test_a_turn_goes_to_the_super_agent_and_the_reply_is_read_back(self) -> None:
        cookie = self.pair()
        self.wait(lambda: self.vs.status()["ready"], "the link is not ready")
        status, data, _ = self.request("POST", "/api/super/ask", {"text": "what waits?"}, cookie=cookie)
        self.assertEqual((status, data["ok"]), (200, True))
        made = next(item for item in self.host.seen if item.get("method") == "createSession")["params"]
        self.assertTrue(made["agent"]["uri"].endswith("/.github/agents/super.agent.md"))
        self.assertEqual((made["config"]["autoApprove"], made["config"]["isolation"]), ("default", "folder"))
        started = self.wait(lambda: next((item["params"]["action"] for item in self.host.seen if item.get("method") == "dispatchAction" and item["params"]["action"]["type"] == "chat/turnStarted"), None), "no turn was sent")
        message = started["message"]
        self.assertTrue(message["text"].startswith("/harness-super\n"))
        self.assertEqual((message["agent"], message["model"]), (made["agent"], {"id": "claude-haiku-5.5"}))
        again = self.request("POST", "/api/super/ask", {"text": "again"}, cookie=cookie)[1]
        self.assertEqual((again["ok"], again["queued"]), (True, True))  # typed while the agent answers: it waits
        self.assertEqual([item["text"] for item in self.request("POST", "/api/super/talk", {})[1]["messages"] if item.get("queued")], ["again"])
        self.assertEqual(self.request("POST", "/api/super/unqueue", {"id": again["id"]}, header=False)[0], 403)
        self.assertEqual(self.request("POST", "/api/super/unqueue", {"id": again["id"]}, origin="https://evil.example")[0], 403)
        self.assertEqual(self.request("POST", "/api/super/unqueue", {"id": again["id"]})[0], 403)  # no cookie
        self.assertEqual(self.request("POST", "/api/super/unqueue", {"id": again["id"]}, cookie=cookie)[1]["ok"], True)
        self.assertEqual(self.request("POST", "/api/super/talk", {})[1]["state"], "thinking")
        turn = started["turnId"]
        self.push({"type": "chat/responsePart", "turnId": turn, "part": {"kind": "markdown", "id": "m", "content": "Open the plan page of the task."}})
        self.push({"type": "chat/usage", "turnId": turn, "usage": {"model": "claude-haiku-5.5", "_meta": {"copilotUsage": {"totalNanoAiu": 240_000_000}, "vscode.modelCall": {"sdkSessionId": "sdk-9"}}}})
        self.push({"type": "chat/turnComplete", "turnId": turn, "duration": 1000})
        talk = self.wait(lambda: (lambda found: found if found["state"] == "idle" else None)(self.request("POST", "/api/super/talk", {})[1]), "the reply was not read back")
        self.assertEqual([(item["role"], item["text"]) for item in talk["messages"]], [("you", "what waits?"), ("agent", "Open the plan page of the task.")])
        self.assertEqual(talk["spent"], 0.24)


if __name__ == "__main__":
    unittest.main()
