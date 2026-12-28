"""The follow-up book of the super agent (`modules/task/superloops.py`, step 21): a loop opens when a message the board pressed went out (not when it was taken back inside the hold), closes when the task ends a turn,
is late at 30 minutes and again at each doubling, goes with its task, and the `follow` proposal opens a `done` or a `time` loop that is pressed with no board call. No model is asked anywhere."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import support  # noqa: F401 - puts the engine on the path

from modules.task import superact, superexec, superhome, superjournal, superloops, supernotes, superrun, superundo
from test_superexec import SERVED, A, B, closed_row, open_row
from test_superrun import MOMENT, TOKEN, text_of
from test_superundo import HoldCase


def view(*mates: Tuple[str, str], items: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    return {"mates": [{"task": task, "state": state} for task, state in mates], "items": items or []}


def stopped(task: str, since: datetime, why: str = "stopped", **more: Any) -> Dict[str, Any]:
    return dict({"task": task, "why": why, "since": superloops.stamp(since), "title": "The task stopped", "said": "Columns renamed. Tests pass."}, **more)


class LoopCase(HoldCase):
    def setUp(self) -> None:
        super().setUp()
        self.loops = superloops.Loops(self.root, now=lambda: self.clock)
        self.run_ = superrun.Runner(self.root, self.board.press, self.board.rows, served=lambda: SERVED, now=lambda: self.clock, sleep=lambda seconds: None, loops=self.loops)
        self.notices: List[Tuple[str, str, str, str]] = []

    def check(self, found: Dict[str, Any]) -> int:
        return self.loops.check(found, lambda *one: self.notices.append(one), self.clock)

    def journal(self, kind: str = "loop") -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for day in superjournal.days(self.root):
            out += [one for one in superjournal.read(self.root, day)["lines"] if one["kind"] == kind]
        return out

    def sent(self) -> str:
        """A send of the super agent, pressed (the hold has passed): the cid."""
        cid = self.send()
        self.after(11)
        self.assertEqual(self.run_.release(self.clock), 1)
        return cid

    def minutes(self, count: float) -> None:
        self.clock = self.loops_opened + timedelta(minutes=count)

    @property
    def loops_opened(self) -> datetime:
        return MOMENT + timedelta(seconds=11)


class OpenTests(LoopCase):
    def test_a_send_that_went_out_opens_a_reply_loop_with_a_reminder_in_30_minutes(self) -> None:
        cid = self.send()
        self.assertEqual(self.loops.items, [])  # held: nothing went out yet
        self.after(11)
        self.run_.release(self.clock)
        found = self.loops.summary()
        self.assertEqual((found["open"], found["overdue"]), (1, 0))
        loop = self.loops.items[0]
        self.assertEqual((loop["id"], loop["task"], loop["wait"], loop["why"], loop["cid"]), ("L1", A, "reply", "sent", cid))
        self.assertEqual((loop["opened"], loop["due"]), ("2026-11-29T14:02:20Z", "2026-11-29T14:32:20Z"))
        self.assertEqual([(one["state"], one["id"], one["task"], one["wait"]) for one in self.journal()], [("opened", "L1", A, "reply")])
        self.assertEqual(superloops.superhome.read_json(self.root, "loops.json").value["loops"][0]["id"], "L1")  # the file is the home's

    def test_a_send_taken_back_inside_the_hold_opens_no_loop(self) -> None:
        cid = self.send()
        self.assertEqual(self.run_.undo(TOKEN, cid, "undo"), {"ok": True, "state": "undone"})
        self.after(30)
        self.run_.release(self.clock)
        self.assertEqual((self.loops.items, self.journal()), ([], []))
        self.assertEqual(self.board.calls, [])

    def test_a_send_that_failed_opens_no_loop(self) -> None:
        self.board.answers["/api/super/send"] = {"status": "failed", "code": 500, "body": {"why": "chat gone"}}
        self.send()
        self.after(11)
        self.run_.release(self.clock)
        self.assertEqual(self.loops.items, [])

    def test_a_steer_and_a_reopen_with_text_open_one_too_and_a_second_message_starts_the_wait_again(self) -> None:
        self.board.table = [open_row(A, state="working"), closed_row(B)]
        found = self.go("hi", [{"kind": "action", "task": A, "action": "steer", "text": "use the new table"}, {"kind": "reopen", "task": B, "text": "run it again"}])
        self.assertEqual([one["status"] for one in found], ["held", "held"])
        self.after(11)
        self.run_.release(self.clock)
        self.assertEqual(sorted(one["task"] for one in self.loops.items), sorted([A, B]))
        first = {one["task"]: one["opened"] for one in self.loops.items}
        self.after(70)
        self.go("again", [{"kind": "action", "task": A, "action": "steer", "text": "and the index"}])
        self.after(90)
        self.run_.release(self.clock)
        self.assertEqual(len(self.loops.items), 2)  # one loop for a task
        again = {one["task"]: one for one in self.loops.items}
        self.assertNotEqual(again[A]["opened"], first[A])
        self.assertEqual((again[B]["opened"], again[A]["n"]), (first[B], 0))

    def test_the_person_pressing_the_redo_of_a_send_is_not_the_super_agent_pressing(self) -> None:
        cid = self.send()
        self.run_.undo(TOKEN, cid, "undo")
        self.run_.undo(TOKEN, cid, "redo")  # the person's own redo: held again
        self.after(30)
        self.run_.release(self.clock)
        self.assertEqual(self.loops.items, [])


class CloseTests(LoopCase):
    def test_a_loop_closes_when_the_task_ends_a_turn_after_it_opened(self) -> None:
        self.sent()
        self.assertEqual(self.check(view((A, "idle"))), 0)  # nothing happened yet
        self.assertEqual(self.check(view((A, "work"))), 1)  # the task works: seen (kept in the file)
        self.assertTrue(self.loops.items[0]["worked"])
        self.assertEqual(self.notices, [])
        self.clock += timedelta(minutes=3)
        self.assertEqual(self.check(view((A, "you"), items=[stopped(A, self.clock - timedelta(seconds=1))])), 1)
        self.assertEqual(self.loops.items, [])
        self.assertEqual(self.notices, [(A, "loop-reply", "L1", "Columns renamed. Tests pass.\nThe task stopped")])
        self.assertEqual([(one["state"], one["why"]) for one in self.journal()], [("opened", "sent"), ("closed", "answered")])

    def test_a_task_that_worked_and_is_idle_again_closed_it_without_an_item(self) -> None:
        self.sent()
        self.check(view((A, "start")))
        self.check(view((A, "idle")))
        self.assertEqual(self.loops.items, [])
        self.assertEqual([one[1] for one in self.notices], ["loop-reply"])

    def test_a_new_task_it_proposes_is_not_its_end(self) -> None:
        """Seen in a walk: the task proposed the fix 7 s before it delivered, the card closed the loop, and nobody was told when it was done."""
        self.loops.open_follow(A, "done")
        self.sent()
        self.clock += timedelta(seconds=30)
        card = stopped(A, self.clock, why="propose", said="Fix the load")
        self.check(view((A, "work"), items=[card]))
        self.assertEqual((len(self.loops.items), self.notices), (2, []))
        self.clock += timedelta(seconds=7)
        self.check(view((A, "you"), items=[card, stopped(A, self.clock, why="accept", said="The cause is found.")]))
        self.assertEqual((self.loops.items, sorted(one[1] for one in self.notices), {one[3] for one in self.notices}), ([], ["loop-done", "loop-reply"], {"The cause is found.\nThe task stopped"}))

    def test_a_task_that_goes_stuck_has_not_answered(self) -> None:
        """Seen in a scenario: the chat ran for more than a minute with no tool call, the queue made it a `stuck` item and the loop closed as "replied: Stuck for 31 min"."""
        self.sent()
        self.check(view((A, "work")))
        self.clock += timedelta(minutes=2)
        self.assertEqual(self.check(view((A, "stuck"), items=[stopped(A, self.clock - timedelta(seconds=30), why="stuck", said="The chat runs, but no tool call for 2 min.")])), 0)
        self.assertEqual((len(self.loops.items), self.notices), (1, []))
        self.minutes(31)
        self.check(view((A, "stuck"), items=[stopped(A, self.clock - timedelta(minutes=29), why="stuck")]))
        self.assertEqual([one[1] for one in self.notices], ["loop-late"])  # still waiting: the reminder comes
        self.check(view((A, "you"), items=[stopped(A, self.clock - timedelta(seconds=1))]))
        self.assertEqual((self.loops.items, [one[1] for one in self.notices]), ([], ["loop-late", "loop-reply"]))  # it ended its turn: the reply

    def test_a_wait_older_than_the_loop_is_not_an_answer(self) -> None:
        self.sent()
        self.check(view((A, "you"), items=[stopped(A, self.loops_opened - timedelta(minutes=5))]))
        self.assertEqual(len(self.loops.items), 1)

    def test_a_turn_the_person_cancelled_closes_it_with_no_centre_line(self) -> None:
        self.sent()
        self.check(view((A, "you"), items=[stopped(A, self.loops_opened + timedelta(seconds=5), "cancelled")]))
        self.assertEqual((self.loops.items, self.notices), ([], []))
        self.assertEqual(self.journal()[-1]["why"], "cancelled")

    def test_a_loop_goes_with_its_task_no_centre_line(self) -> None:
        self.sent()
        self.loops.open_follow(B, "done", "", "c-1")
        self.check(view((B, "work")))  # A is closed or archived: not in the queue's mates
        self.assertEqual([one["task"] for one in self.loops.items], [B])
        self.assertEqual(self.notices, [])
        gone = [one for one in self.journal() if one["state"] == "cleared"]
        self.assertEqual([(one["task"], one["why"]) for one in gone], [(A, "closed")])
        self.check(view())
        self.assertEqual(self.loops.items, [])

    def test_a_view_with_no_mates_judges_nothing(self) -> None:
        self.sent()
        self.assertEqual(self.check({"items": []}), 0)
        self.assertEqual(len(self.loops.items), 1)


class LateTests(LoopCase):
    def test_a_reply_loop_is_late_at_30_minutes_and_again_at_60_and_120(self) -> None:
        self.sent()
        self.minutes(29)
        self.check(view((A, "idle")))
        self.assertEqual(self.notices, [])
        self.minutes(30)
        self.check(view((A, "idle")))
        self.assertEqual(self.notices, [(A, "loop-late", "L1:1", "30")])
        self.assertEqual(self.loops.summary()["overdue"], 1)
        self.check(view((A, "idle")))  # the same minute again: not a second line
        self.assertEqual(len(self.notices), 1)
        self.minutes(59)
        self.check(view((A, "idle")))
        self.assertEqual(len(self.notices), 1)
        self.minutes(60)
        self.check(view((A, "idle")))
        self.minutes(119)
        self.check(view((A, "idle")))
        self.minutes(120)
        self.check(view((A, "idle")))
        self.assertEqual([(one[1], one[2], one[3]) for one in self.notices], [("loop-late", "L1:1", "30"), ("loop-late", "L1:2", "60"), ("loop-late", "L1:3", "120")])
        self.assertEqual([one["minutes"] for one in self.journal() if one["state"] == "overdue"], [30, 60, 120])

    def test_a_board_that_was_away_gives_one_reminder_and_the_next_one_is_the_next_doubling(self) -> None:
        self.sent()
        self.minutes(300)
        self.check(view((A, "idle")))
        self.assertEqual([(one[2], one[3]) for one in self.notices], [("L1:4", "300")])
        self.assertEqual(self.loops.items[0]["due"], superloops.stamp(self.loops_opened + timedelta(minutes=480)))

    def test_the_answer_closes_it_and_a_late_line_is_handled_once_the_loop_is_gone(self) -> None:
        notes = supernotes.Notes(self.root, threaded=False, local_day=lambda: superhome.local_day(MOMENT))
        notes.loop_open = self.loops.is_open
        self.sent()
        self.minutes(31)
        self.loops.check(view((A, "idle")), notes.add_loop, self.clock)
        found = notes.topic(view((A, "idle")))["items"]
        self.assertEqual([(one["task"], one["kind"], one["said"], one["handled"]) for one in found], [(A, "loop-late", "31", False)])
        self.loops.check(view((A, "work")), notes.add_loop, self.clock)
        self.loops.check(view((A, "idle")), notes.add_loop, self.clock)
        found = notes.topic(view((A, "idle")))["items"]
        self.assertEqual([(one["kind"], one["handled"]) for one in found], [("loop-late", True), ("loop-reply", True)])
        self.assertEqual([one["why"] for one in self.journal("note")], ["loop-late", "loop-reply"])  # a centre line is a note of the journal

    def test_a_done_loop_gives_no_line_only_a_colour_on_the_tray_after_30_minutes(self) -> None:
        self.loops.open_follow(A, "done", "", "c-1")
        self.clock += timedelta(minutes=29)
        self.assertEqual(self.loops.summary()["overdue"], 0)
        self.clock += timedelta(minutes=2)
        self.check(view((A, "work")))
        self.assertEqual((self.notices, self.loops.summary()["overdue"]), ([], 1))


class FollowTests(LoopCase):
    def follow(self, **more: Any) -> List[Dict[str, Any]]:
        self.board.table = [open_row(A, state="working"), open_row(B)]
        return self.go("tell me when it finishes", [dict({"kind": "follow", "task": A, "wait": "done"}, **more)])

    def test_a_follow_for_done_is_pressed_by_code_with_no_board_call_and_closes_when_the_task_stops(self) -> None:
        found = self.follow()
        self.assertEqual((found[0]["status"], found[0]["verdict"], found[0]["action"]), ("done", "do", "follow"))
        self.assertEqual(self.board.calls, [])  # nothing is pressed on the task
        loop = self.loops.items[0]
        self.assertEqual((loop["wait"], loop["why"], loop["due"], loop["cid"]), ("done", "follow", "", found[0]["cid"]))
        self.assertEqual([(one["state"], one["act"]) for one in self.lines()], [("start", "follow"), ("done", "follow")])
        self.check(view((A, "work")))
        self.clock += timedelta(minutes=10)
        self.check(view((A, "you"), items=[stopped(A, self.clock, "accept")]))
        self.assertEqual((self.loops.items, [(one[0], one[1]) for one in self.notices]), ([], [(A, "loop-done")]))

    def test_a_follow_for_a_time_gives_one_centre_line_at_the_time_and_closes(self) -> None:
        at = (self.clock + timedelta(hours=1)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")
        found = self.follow(wait="time", at=at)
        self.assertEqual(found[0]["status"], "done")
        self.assertEqual(self.loops.items[0]["due"], superloops.stamp(self.clock + timedelta(hours=1)))
        self.clock += timedelta(minutes=59)
        self.check(view((A, "work")))
        self.assertEqual((len(self.loops.items), self.notices), (1, []))
        self.clock += timedelta(minutes=2)
        self.check(view((A, "work")))
        self.assertEqual((self.loops.items, [(one[0], one[1], one[2]) for one in self.notices]), ([], [(A, "loop-time", "L1")]))
        self.check(view((A, "work")))
        self.assertEqual(len(self.notices), 1)

    def test_the_time_may_be_a_clock_time_of_the_day_and_a_past_time_is_refused(self) -> None:
        local = self.clock.astimezone()
        later = (local + timedelta(hours=2)).strftime("%H:%M")
        self.assertEqual(self.follow(wait="time", at=later)[0]["status"], "done")
        due = superloops.supernotes.when(self.loops.items[0]["due"])
        self.assertGreater(due, self.clock)
        self.assertLessEqual(due, self.clock + timedelta(hours=26))
        found = self.follow(wait="time", at="2020-01-01T10:00:00+00:00")
        self.assertEqual((found[0]["status"], found[0]["said"]), ("failed", "past"))
        self.assertEqual(len(self.loops.items), 1)

    def test_the_same_follow_twice_is_one_loop_and_the_undo_takes_it_away_and_the_redo_opens_it_again(self) -> None:
        first = self.follow()[0]["cid"]
        cid = self.go("again", [{"kind": "follow", "task": A, "wait": "done"}])[0]["cid"]
        self.assertEqual(len(self.loops.items), 1)
        self.assertEqual((self.loops.items[0]["cid"], first != cid), (cid, True))  # the press the page shows now
        self.assertEqual(self.state_of(cid)["can"], "undo")
        self.assertEqual(self.run_.undo(TOKEN, cid, "undo"), {"ok": True, "state": "undone"})
        self.assertEqual(self.loops.items, [])
        self.assertEqual([one["state"] for one in self.journal()], ["opened", "cleared"])
        self.assertEqual(self.board.calls, [])
        self.assertEqual(self.run_.undo(TOKEN, cid, "redo"), {"ok": True, "state": "done"})
        self.assertEqual([one["task"] for one in self.loops.items], [A])
        self.assertEqual(self.run_.undo(TOKEN, cid, "undo"), {"ok": True, "state": "undone"})  # the redo's loop carries the cid of the press it repeats: it can be taken back again
        self.assertEqual(self.loops.items, [])

    def test_an_undo_of_a_follow_whose_loop_is_gone_says_so(self) -> None:
        cid = self.follow()[0]["cid"]
        self.check(view())  # the task went
        self.assertEqual(self.run_.undo(TOKEN, cid, "undo"), {"ok": False, "why": "gone"})

    def test_the_proposal_checks(self) -> None:
        rows = [open_row(A), closed_row(B)]
        found = superact.check([{"kind": "follow", "task": A, "wait": "done"}, {"kind": "follow", "task": A, "wait": "time", "at": "15:30"}, {"kind": "follow", "task": A, "wait": "time", "at": "2026-12-01T09:00"},
                                {"kind": "follow", "task": A, "wait": "time"}, {"kind": "follow", "task": A, "wait": "time", "at": "25:00"}, {"kind": "follow", "task": A, "wait": "soon"},
                                {"kind": "follow", "task": B, "wait": "done"}, {"kind": "follow", "task": "nobody", "wait": "done"}, {"kind": "follow", "wait": "done"}], rows)
        self.assertEqual([(one["ok"], one.get("why", "")) for one in found],
                         [(True, ""), (True, ""), (True, ""), (False, "at"), (False, "at"), (False, "wait"), (False, "closed"), (False, "unknown"), (False, "unknown")])
        self.assertEqual(found[1]["at"], "15:30")

    def test_a_follow_is_a_code_only_action_with_its_own_call_and_two_of_them_are_not_a_dup(self) -> None:
        self.assertIn("follow", superexec.CAN_PRESS)
        rows = [open_row(A)]
        both = superexec.decide("ask", "x", [{"kind": "follow", "task": A, "wait": "done"}, {"kind": "follow", "task": A, "wait": "time", "at": "23:59"}], rows, SERVED, "t1")
        self.assertEqual([one["verdict"] for one in both], ["do", "do"])
        self.assertEqual(both[0]["calls"], [{"path": superundo.LOOP_PATH, "body": {"task": A, "wait": "done"}}])
        self.assertEqual(superexec.decide("ask", "x", [{"kind": "follow", "task": A, "wait": "done"}] * 2, rows, SERVED, "t1")[1]["why"], "dup")
        self.assertEqual(superexec.decide("summary", "x", [{"kind": "follow", "task": A, "wait": "done"}], rows, SERVED, "t1")[0]["verdict"], "card")  # only a turn the person typed

    def test_without_the_pairing_it_is_a_card(self) -> None:
        self.board.table = [open_row(A)]
        found = self.run_.run("t1", "ask", "x", text_of([{"kind": "follow", "task": A, "wait": "done"}]), token=None)
        self.assertEqual((found[0]["verdict"], found[0]["why"], self.loops.items), ("card", "unpaired", []))


class BookTests(LoopCase):
    def test_at_most_50_are_open_the_oldest_is_dropped_with_a_line_and_a_centre_line(self) -> None:
        for number in range(51):
            self.assertTrue(self.loops.open_follow(f"task-{number:02d}", "done", "", f"c-{number}")["ok"])
        self.assertEqual(len(self.loops.items), superloops.MAX_OPEN)
        self.assertEqual(self.loops.items[0]["task"], "task-01")
        dropped = [one for one in self.journal() if one["state"] == "dropped"]
        self.assertEqual([(one["task"], one["why"], one["id"]) for one in dropped], [("task-00", "full", "L1")])
        self.check(view(*[(f"task-{number:02d}", "idle") for number in range(51)]))
        self.assertEqual([(one[0], one[1], one[2]) for one in self.notices], [("task-00", "loop-dropped", "L1")])

    def test_the_book_survives_a_restart_and_numbers_do_not_come_back(self) -> None:
        self.loops.open_follow(A, "done", "", "c-1")
        self.loops.open_follow(B, "done", "", "c-2")
        self.loops.remove_cid("c-2")
        again = superloops.Loops(self.root, now=lambda: self.clock)
        self.assertEqual([(one["id"], one["task"]) for one in again.summary()["items"]], [("L1", A)])
        self.assertEqual(again.open_follow(B, "done", "", "c-3")["id"], "L3")

    def test_the_summary_for_the_tray(self) -> None:
        self.sent()
        self.loops.open_follow(B, "done", "", "c-9")
        found = self.loops.summary()
        self.assertEqual((found["open"], found["overdue"]), (2, 0))
        self.assertEqual(sorted(found["items"][0]), ["due", "id", "opened", "overdue", "task", "wait"])

    def test_bad_asks_are_refused(self) -> None:
        self.assertEqual(self.loops.open_follow("", "done")["why"], "task")
        self.assertEqual(self.loops.open_follow(A, "reply")["why"], "wait")
        self.assertEqual(self.loops.open_follow(A, "time", "tomorrow")["why"], "at")
        self.assertEqual(self.loops.remove_cid("nope"), {"ok": False, "why": "gone"})
        self.assertIsNone(self.loops.open_reply(""))
        self.assertEqual(self.loops.items, [])
