"""While the person was away, one day of the super agent, and the endpoints (`modules/task/superday.py`, step 21): everything comes from the journal, nothing calls the model."""

from __future__ import annotations

import re
import unittest
from pathlib import Path
from datetime import datetime, timedelta
from typing import Any, Dict, List

import support  # noqa: F401 - puts the engine on the path
from support import HarnessTestCase

from core import messages
from modules.task import boardacts, superbrain, superday, superhome, superjournal, superloops
from taskcase import TASK
from test_superbrain import DAY, BrainCase, FakeLink, many
from test_superexec import A, B, open_row
from test_superrun import MOMENT, TOKEN
from test_superundo import HoldCase
from test_boardserve import ServeCase


def put(root: Any, kind: str, moment: datetime, **fields: Any) -> None:
    assert superjournal.append(root, kind, moment=moment, **fields)


class AwayCase(HarnessTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.clock = MOMENT
        self.away = superday.Away(self.root, now=lambda: self.clock)

    def at(self, minutes: float) -> datetime:
        return MOMENT + timedelta(minutes=minutes)

    def events(self) -> None:
        """What happened while the person was away: three hours after the last sign."""
        put(self.root, "note", self.at(10), id="n1", task=A, why="accept", since="", said="Delivered. All 42 tests pass.")
        put(self.root, "note", self.at(20), id="n2", task=B, why="error", since="", said="The turn ended in an error")
        put(self.root, "note", self.at(30), id="n3", task=A, why="plan", since="", said="The plan waits for you")
        put(self.root, "note", self.at(35), id="n4", task=B, why="cancelled", since="", said="you stopped it")
        put(self.root, "did", self.at(40), state="start", by="super", task=A, act="send", cid="c-1", text="rerun the load")
        put(self.root, "did", self.at(41), state="done", by="super", task=A, act="send", cid="c-1")
        put(self.root, "did", self.at(42), state="failed", by="super", task=B, act="pause", cid="c-2", why="no")
        put(self.root, "pressed", self.at(50), by="you", task=A, act="accept", result="done")
        put(self.root, "loop", self.at(60), id="L1", state="cleared", task=B, wait="reply", why="closed")
        put(self.root, "loop", self.at(61), id="L2", state="closed", task=A, wait="reply", why="answered")  # its centre line is a note: not a second row
        put(self.root, "turn", self.at(65), turn="t1", layer="super", cost=0.1, what="ask")


class AwayTests(AwayCase):
    def test_the_block_comes_after_a_gap_of_more_than_two_hours_and_every_row_is_a_line_of_the_journal(self) -> None:
        self.assertEqual(self.away.seen(), {"ok": True, "away": None})  # the first sign: nothing to compare with
        self.events()
        self.clock = self.at(181)  # 3 hours and a minute
        found = self.away.seen()["away"]
        self.assertEqual((found["id"], found["from"], found["to"], found["more"]), ("2026-11-29T14:02:09Z", "2026-11-29T14:02:09Z", "2026-11-29T17:03:09Z", 0))
        self.assertEqual(found["counts"], {"delivered": 1, "errors": 1, "waiting": 1, "pressed": 1})
        self.assertEqual([(row["kind"], row["task"]) for row in found["rows"]], [("delivered", A), ("error", B), ("waiting", A), ("pressed", A), ("cleared", B)])
        self.assertEqual([row["text"] for row in found["rows"]], ["Delivered. All 42 tests pass.", "The turn ended in an error", "The plan waits for you", "send rerun the load", "closed"])
        for row in found["rows"]:  # traceable: `src` is the day and the number of the line
            day, number = row["src"].rsplit(":", 1)
            line = superjournal.read(self.root, day)["lines"][int(number)]
            self.assertEqual((line["at"], str(line.get("task"))), (row["at"], row["task"]))
        self.assertFalse(any(row["task"] == B and row["kind"] == "answered" for row in found["rows"]))

    def test_nothing_before_two_hours_and_a_quiet_gap_gives_no_block(self) -> None:
        self.away.seen()
        self.events()
        self.clock = self.at(119)
        self.assertEqual(self.away.seen()["away"], None)
        self.assertIsNone(self.away.block())
        quiet = superday.Away(self.root, now=lambda: self.at(1000))  # a gap with nothing in it (the lines are older than the sign it remembers)
        quiet.last = self.at(400)
        self.assertIsNone(quiet.block())

    def test_it_is_shown_once_per_return_until_the_person_has_read_it(self) -> None:
        self.away.seen()
        self.events()
        self.clock = self.at(200)
        first = self.away.seen()["away"]
        self.clock = self.at(201)
        self.assertEqual(self.away.seen()["away"], first)  # the next minute's sign is no new return
        self.assertEqual(self.away.block(), first)
        self.assertEqual(self.away.seen(ack="not-the-id")["away"], first)
        self.assertIsNone(self.away.seen(ack=first["id"])["away"])
        self.clock = self.at(202)
        self.assertEqual((self.away.seen()["away"], self.away.block()), (None, None))  # not built again for the same gap
        put(self.root, "note", self.at(300), id="n9", task=B, why="accept", since="", said="Delivered.")
        self.clock = self.at(500)  # a second return
        second = self.away.seen()["away"]
        self.assertEqual((second["id"] != first["id"], [row["task"] for row in second["rows"]]), (True, [B]))

    def test_a_page_that_asks_for_the_talk_before_its_first_sign_gets_the_block_and_the_sign_keeps_it(self) -> None:
        self.away.seen()
        self.events()
        self.clock = self.at(240)
        asked = self.away.block()
        self.assertEqual(asked["counts"]["delivered"], 1)
        self.assertEqual(self.away.seen()["away"], asked)
        self.assertEqual(self.away.block(), asked)

    def test_the_last_sign_survives_a_restart(self) -> None:
        self.away.seen()
        self.assertEqual(superhome.read_json(self.root, "seen.json").value, {"at": "2026-11-29T14:02:09Z"})
        self.events()
        again = superday.Away(self.root, now=lambda: self.at(300))
        self.assertEqual(again.block()["counts"]["delivered"], 1)

    def test_a_long_away_keeps_the_newest_rows_and_counts_the_rest(self) -> None:
        self.away.seen()
        for number in range(60):
            put(self.root, "note", self.at(5 + number), id=f"n{number}", task=A, why="plan", since=f"s{number}", said=f"wait {number}")
        self.clock = self.at(400)
        found = self.away.seen()["away"]
        self.assertEqual((len(found["rows"]), found["more"], found["counts"]["waiting"]), (superday.MAX_ROWS, 20, 60))
        self.assertEqual(found["rows"][-1]["text"], "wait 59")


class TalkTests(BrainCase):
    def test_the_talk_carries_the_tray_and_the_block_and_the_model_is_never_asked(self) -> None:
        root = self.root
        loops = superloops.Loops(root, now=lambda: DAY.astimezone())
        away = superday.Away(root, now=lambda: DAY.astimezone() + timedelta(hours=3))
        self.brain.loops, self.brain.away = loops, away
        plain = self.brain.talk()
        self.assertEqual(plain["loops"], {"open": 0, "overdue": 0, "items": []})
        self.assertNotIn("away", plain)
        loops.open_follow(A, "done", "", "c-1")
        away.last = DAY.astimezone()
        put(root, "note", DAY.astimezone() + timedelta(minutes=30), id="n1", task=A, why="accept", since="", said="Delivered.")
        found = self.brain.talk()
        self.assertEqual((found["loops"]["open"], found["loops"]["items"][0]["task"], found["loops"]["items"][0]["wait"]), (1, A, "done"))
        self.assertEqual([row["kind"] for row in found["away"]["rows"]], ["delivered"])
        self.assertEqual(self.link.sent, [])  # code only: no turn was sent to the chat


class DayCase(HoldCase):
    def build(self) -> None:
        """A day: a send (held, then pressed), a pause the person took back, a refused archive, a send taken back in the hold, and what the person pressed."""
        self.board.table = [open_row(A, chat={"bound": True}), open_row(B)]
        self.cids = {}
        self.cids["send"] = self.go("t", [{"kind": "send", "task": A, "text": "rerun the load"}])[0]["cid"]
        self.after(11)
        self.run_.release(self.clock)
        self.cids["pause"] = self.go("t", [{"kind": "action", "task": B, "action": "pause"}])[0]["cid"]
        self.assertEqual(self.run_.undo(TOKEN, self.cids["pause"], "undo"), {"ok": True, "state": "undone"})
        self.cids["held"] = self.go("t", [{"kind": "send", "task": B, "text": "never mind"}])[0]["cid"]
        self.assertEqual(self.run_.undo(TOKEN, self.cids["held"], "undo")["state"], "undone")
        self.board.answers["/api/title"] = {"status": "failed", "code": 500, "body": {"why": "nope"}}
        self.cids["rename"] = self.go("t", [{"kind": "action", "task": A, "action": "rename", "title": "New name"}])[0]["cid"]
        put(self.root, "pressed", self.clock, by="you", task=A, act="close", result="done", cid="c-p1")
        put(self.root, "pressed", self.clock, by="you", task=B, act="approve-plan", result="failed", cid="c-p2")
        put(self.root, "note", self.clock, id="n1", task=A, why="accept", since="", said="Delivered.")
        put(self.root, "note", self.clock, id="n2", task=B, why="error", since="", said="Error.")
        put(self.root, "turn", self.clock, turn="t1", layer="super", cost=0.1, what="ask")
        put(self.root, "loop", self.clock, id="L1", state="closed", task=A, wait="reply", why="answered")

    def day(self, **more: Any) -> Dict[str, Any]:
        return superday.day(self.root, now=MOMENT, **more)


class DayTests(DayCase):
    def test_the_counts_match_the_journal_and_each_row_is_one_press(self) -> None:
        self.build()
        found = self.day(lang="en")
        self.assertEqual((found["ok"], found["day"]), (True, superhome.local_day(MOMENT)))
        rows = {row.get("cid"): row for row in found["rows"]}
        self.assertEqual([(row["by"], row["task"], row["act"], row["result"]) for row in found["rows"] if row.get("cid") in self.cids.values()],
                         [("super", A, "send", "done"), ("super", B, "pause", "undone"), ("super", B, "send", "undone"), ("super", A, "rename", "failed")])
        lines = superjournal.read(self.root, found["day"])["lines"]
        did_done = [line for line in lines if line["kind"] == "did" and line["state"] == "done"]
        mine = [line for line in did_done if line["by"] == "super" and "undo_of" not in line and line["cid"] in rows and rows[line["cid"]]["result"] == "done"]
        taken_back = [line for line in did_done if line["by"] == "person"]
        pressed = [line for line in lines if line["kind"] == "pressed" and line["result"] == "done"]
        self.assertEqual(found["counts"], {"super": len(mine), "you": len(pressed) + len(taken_back)})
        self.assertEqual(found["counts"], {"super": 1, "you": 2})  # the board pressed the send; you pressed close, and your undo of the pause is your press
        undo_row = [row for row in found["rows"] if row.get("undo_of") == self.cids["pause"]][0]
        self.assertEqual((undo_row["by"], undo_row["act"], undo_row["result"]), ("you", "resume", "done"))
        self.assertEqual(rows[self.cids["pause"]]["undo"]["can"], "redo")  # a press that was taken back can be repeated
        self.assertNotIn("undo", rows[self.cids["send"]])  # a sent message cannot be taken back
        self.assertEqual([row["result"] for row in found["rows"] if row["by"] == "you" and row.get("cid", "").startswith("c-p")], ["done", "failed"])

    def test_the_diary_is_made_from_fixed_sentences_in_both_languages(self) -> None:
        self.build()
        en = self.day(lang="en")["diary"]
        self.assertEqual(en, ["Today the board pressed 1 for you; you pressed 2.", "Delivered: " + A + ".", "Errors: " + B + ".", "Taken back: 2.", "Follow-ups closed: 1.", "Chats with you: 1."])
        zh = self.day(lang="zh")["diary"]
        self.assertEqual(zh[0], "今天它替你按了 1 下，你按了 2 下。")
        self.assertEqual(zh[1:3], ["交付了：" + A + "。", "出错了：" + B + "。"])
        self.assertEqual(len(zh), len(en))
        for sentence in en:
            self.assertFalse(re.search(r"\{\w+\}", sentence))
        for language in ("en", "zh"):  # every template has the same holes in both languages
            keys = [name for name in messages.table(language) if name.startswith("super.diary.")]
            self.assertTrue(keys)
        self.assertEqual({name: sorted(re.findall(r"\{(\w+)\}", text)) for name, text in messages.table("en").items() if name.startswith("super.diary.")},
                         {name: sorted(re.findall(r"\{(\w+)\}", text)) for name, text in messages.table("zh").items() if name.startswith("super.diary.")})

    def test_a_quiet_day_and_many_names(self) -> None:
        for number in range(5):
            put(self.root, "note", MOMENT, id=f"n{number}", task=f"task-{number}", why="accept", since="", said="x")
        found = self.day(lang="en")
        self.assertEqual(found["diary"], ["Today nothing was pressed.", "Delivered: task-0, task-1, task-2 +2."])
        self.assertEqual((found["counts"], found["rows"]), ({"super": 0, "you": 0}, []))

    def test_a_long_task_name_is_cut_in_the_diary_but_whole_in_diary_full_and_a_failed_press_says_why(self) -> None:
        long = "customer-orders-nightly-load-reconciliation-retry-v2-staging-eu-west"
        put(self.root, "note", MOMENT, id="n1", task=long, why="accept", since="", said="x")
        put(self.root, "did", MOMENT, state="start", by="super", task=A, act="pause", cid="c-9")
        put(self.root, "did", MOMENT, state="failed", by="super", task=A, act="pause", cid="c-9", why="the task is not running")
        found = self.day(lang="en")
        self.assertIn("…", found["diary"][1])
        self.assertNotIn(long, found["diary"][1])
        self.assertIn(long, " ".join(found["diary_full"]))
        self.assertEqual([row.get("why") for row in found["rows"]], ["the task is not running"])

    def test_the_two_lines_of_a_note_stay_apart_for_the_page(self) -> None:
        put(self.root, "note", MOMENT, id="n1", task=A, why="accept", since="", said="Delivered. Please accept on the board.\nto accept")
        rows = superday.rows_between(self.root, MOMENT - timedelta(minutes=1), MOMENT + timedelta(minutes=1))["rows"]
        self.assertEqual(rows[0]["text"], "Delivered. Please accept on the board.\nto accept")

    def test_an_earlier_day_only_when_it_has_a_journal_file(self) -> None:
        yesterday = MOMENT - timedelta(days=1)
        put(self.root, "pressed", yesterday, by="you", task=A, act="close", result="done")
        key = superhome.local_day(yesterday)
        found = superday.day(self.root, key, "en", MOMENT)
        self.assertEqual((found["ok"], found["day"], found["counts"], found["diary"][0]), (True, key, {"super": 0, "you": 1}, "On this day the board pressed 0 for you; you pressed 1."))
        self.assertIn(key, found["days"])
        for wrong in ("2020-01-01", "yesterday", "2026-13-45x", "../x"):
            self.assertEqual(superday.day(self.root, wrong, "en", MOMENT), {"ok": False, "why": "day"})
        self.assertEqual(superday.day(self.root, None, "en", MOMENT)["day"], superhome.local_day(MOMENT))  # today, with no file yet

    def test_the_model_is_never_asked(self) -> None:
        self.build()
        link = FakeLink()
        brain = superbrain.Brain(self.root, link, lambda: many(2), now=lambda: DAY, threaded=False)
        self.day()
        brain.talk()
        self.assertEqual(link.sent, [])


class PageWayBackTests(unittest.TestCase):
    def test_today_has_its_own_way_back(self) -> None:
        """1.9.7 (the person, 2026-12-05): the header's Today button sits in the quick row, which Today hides: the page itself has Back, and Esc leaves it."""
        web = Path(__file__).resolve().parents[1] / "engine" / "modules" / "task" / "web"
        day = (web / "superday.js").read_text(encoding="utf-8")
        self.assertIn('class: "sg-back"', day)
        self.assertEqual(day.count("node.replaceChildren(top(), "), 3)  # loading and both errors
        self.assertIn("top(),\n      h(\"div\", {class: \"sg-big\"}", day)
        self.assertIn('event.key !== "Escape" || !on', day)
        self.assertIn(".sa.sg-dayon>.sa-quick", (web / "supergrow.css").read_text(encoding="utf-8"))  # the reason: the quick row is hidden


class RouteTests(ServeCase):
    def test_the_two_new_routes_need_a_paired_browser(self) -> None:
        for path in ("/api/super/seen", "/api/super/day"):
            self.assertEqual(self.request("POST", path, {}, header=False)[0], 403)
            self.assertEqual(self.request("POST", path, {}, origin="https://evil.example")[0], 403)
            status, data, _ = self.request("POST", path, {})
            self.assertEqual((status, data.get("unpaired")), (403, True))  # no cookie: an agent's request
        cookie = self.pair()
        inside = "Mozilla/5.0 Electron/30 Code/1.100 Safari/537.36"
        self.assertEqual(self.request("POST", "/api/super/seen", {}, cookie=cookie, agent=inside)[0], 403)  # a browser inside the editor is never paired
        status, data, _ = self.request("POST", "/api/super/seen", {}, cookie=cookie)
        self.assertEqual((status, data["ok"], data["away"]), (200, True, None))
        status, data, _ = self.request("POST", "/api/super/day", {"lang": "en"}, cookie=cookie)
        self.assertEqual((status, data["ok"], data["day"], data["counts"]), (200, True, superhome.local_day(), {"super": 0, "you": 0}))
        self.assertEqual(data["diary"], ["Today nothing was pressed."])
        self.assertEqual(self.request("POST", "/api/super/day", {"day": "2020-01-01"}, cookie=cookie)[1]["why"], "day")

    def test_the_talk_has_the_tray(self) -> None:
        found = self.request("POST", "/api/super/talk", {})[1]
        self.assertEqual(found["loops"], {"open": 0, "overdue": 0, "items": []})
        self.assertNotIn("away", found)

    def test_what_a_page_pressed_is_a_line_of_the_journal_and_what_the_board_pressed_is_not_told_twice(self) -> None:
        board = self.served_boards[0]
        self.assertEqual(board.acts.pressed, board.journal_pressed)
        board.acts._run("c-page1", TASK, lambda: (200, {"result": None}, [], False), by="page", path="/api/close", data={"task": TASK})  # noqa: SLF001
        board.acts._run("c-super1", TASK, lambda: (200, {"result": None}, [], False), by="super", path="/api/close", data={"task": TASK})  # noqa: SLF001
        board.super_run.own("c-owned")
        board.acts._run("c-owned", TASK, lambda: (200, {"result": None}, [], False), by="page", path="/api/pause", data={"task": TASK})  # noqa: SLF001  # the person's undo of a press
        board.acts._run("c-quiet", "super", lambda: (200, {"ok": True}, [], False), raw=True, by="page", path="/api/super/history/act", data={"day": "2020-01-01"})  # noqa: SLF001
        lines = [line for line in superjournal.read(board.root, superhome.local_day())["lines"] if line["kind"] == "pressed"]
        self.assertEqual([(line["by"], line["task"], line["act"], line["result"], line["cid"]) for line in lines], [("you", TASK, "close", "done", "c-page1")])
        board.acts._run("c-bad", TASK, lambda: (500, {"error": "x"}, [], False), by="page", path="/api/close", data={"task": TASK})  # noqa: SLF001
        lines = [line for line in superjournal.read(board.root, superhome.local_day())["lines"] if line["kind"] == "pressed"]
        self.assertEqual(lines[-1]["result"], "failed")
        found = self.request("POST", "/api/super/day", {"lang": "en"}, cookie=self.pair())[1]
        self.assertEqual((found["counts"], [row["result"] for row in found["rows"]]), ({"super": 0, "you": 1}, ["done", "failed"]))
