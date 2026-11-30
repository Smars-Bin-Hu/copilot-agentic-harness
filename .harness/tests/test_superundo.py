"""Hold, undo and redo of what the super agent presses (design section 15): `superrun.Runner` (the hold, the timer's release, the endpoint's `undo`), `superundo` (the state from the journal) and `/api/super/undo`."""

from __future__ import annotations

import json
import unittest
from datetime import timedelta
from typing import Any, Dict, List, Optional
from unittest import mock

import support  # noqa: F401 - puts the engine on the path
from support import HarnessTestCase

from modules.task import boardserve, superbrain, superexec, superhome, superjournal, superrun, superundo, taskarchive
from taskcase import TASK
from test_boardacts import ActsCase
from test_superbrain import DAY, FakeLink
from test_superexec import SERVED, A, B, closed_row, open_row
from test_superrun import DONE, MOMENT, TOKEN, FakeBoard, act, text_of

EVERY_ACT = SERVED + ["steer", "stop", "task link", "rename", "dismiss action", "retry", "compact", "save report"]


class ByBoard(FakeBoard):
    """The fake board, which also tells who pressed (the `by` the runner passes for a press that is the person's)."""

    def press(self, token: str, path: str, body: Dict[str, Any], cid: str, wait: float = 150.0, by: str = "super") -> Dict[str, Any]:
        found = super().press(token, path, body, cid, wait)
        self.calls[-1]["by"] = by
        return found


class HoldCase(HarnessTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.board = ByBoard()
        self.clock = MOMENT
        self.turns = 0
        patch = mock.patch.object(taskarchive, "remembered", lambda root: "/archive")  # the folder the person remembered
        patch.start()
        self.addCleanup(patch.stop)
        self.run_ = superrun.Runner(self.root, self.board.press, self.board.rows, served=lambda: SERVED, now=lambda: self.clock, sleep=lambda seconds: None)

    def go(self, words: str, items: List[Any], turn: str = "") -> List[Dict[str, Any]]:
        self.turns += 1
        return self.run_.run(turn or f"t{self.turns}", "ask", words, text_of(items), token=TOKEN)

    def lines(self) -> List[Dict[str, Any]]:
        return [one for one in superjournal.read(self.root, superhome.local_day(MOMENT))["lines"] if one["kind"] == "did"]

    def after(self, seconds: float) -> None:
        self.clock = MOMENT + timedelta(seconds=seconds)

    def state_of(self, cid: str) -> Dict[str, str]:
        return superundo.can_of(superundo.trace(self.lines_all(), cid))

    def lines_all(self) -> List[Dict[str, Any]]:
        return superjournal.read(self.root, superhome.local_day(MOMENT))["lines"]

    def send(self) -> str:
        self.board.table = [open_row(A, chat={"bound": True})]
        found = self.go(f"tell {A} to rerun", [{"kind": "send", "task": A, "text": "please rerun the load"}], turn="t1")
        self.assertEqual(found[0]["status"], "held")
        return found[0]["cid"]


class HeldTests(HoldCase):
    def test_a_send_is_held_ten_seconds_and_nothing_is_pressed_until_it_is_due(self) -> None:
        cid = self.send()
        held = self.lines()
        self.assertEqual([(one["state"], one["act"], one["by"], one["cid"]) for one in held], [("held", "send", "super", cid)])
        self.assertEqual(held[0]["due"], "2026-11-29T14:02:19Z")  # now + HOLD (10 s), UTC
        self.assertEqual(held[0]["text"], "please rerun the load")
        self.assertEqual(superundo.unpack(held[0]), [{"path": "/api/super/send", "body": {"task": A, "text": "please rerun the load"}}])  # the calls are in the line; never the token
        self.assertNotIn(TOKEN, json.dumps(held))
        self.assertEqual(self.board.calls, [])
        self.after(9)
        self.assertEqual((self.run_.release(self.clock), self.board.calls), (0, []))
        self.assertTrue(self.run_.waiting())
        self.assertEqual(self.state_of(cid), {"can": "cancel", "due": "2026-11-29T14:02:19Z", "via": ""})

    def test_at_due_the_same_cid_is_pressed_by_super_with_the_token_kept_in_memory_and_the_usual_lines(self) -> None:
        cid = self.send()
        self.after(10)
        self.assertEqual(self.run_.release(self.clock), 1)
        self.assertEqual([(call["path"], call["cid"], call["token"], call["by"]) for call in self.board.calls], [("/api/super/send", cid, TOKEN, "super")])
        self.assertEqual([(one["state"], one["by"]) for one in self.lines()], [("held", "super"), ("start", "super"), ("done", "super")])
        self.assertEqual({one["cid"] for one in self.lines()}, {cid})
        self.assertFalse(self.run_.waiting())
        self.assertEqual(self.run_.release(self.clock), 0)  # once
        self.assertEqual(len(self.board.calls), 1)
        self.assertNotIn(TOKEN, json.dumps(self.lines()))
        self.assertEqual(self.state_of(cid), {"can": "none", "due": "", "via": ""})  # a message that went out cannot be taken back

    def test_steer_a_reopen_with_text_and_archive_are_held_but_not_a_pause_or_a_reopen_without_text(self) -> None:
        self.board.table = [open_row(A, state="working"), closed_row(B)]
        found = self.go("steer and archive", [act(A, "steer", text="slow down"), act(B, "archive")])
        self.assertEqual([one["status"] for one in found], ["held", "held"])
        self.assertEqual([one["act"] for one in self.lines()], ["steer", "archive"])
        self.assertEqual(self.board.calls, [])
        self.after(10)
        self.run_.release(self.clock)
        self.assertEqual([call["path"] for call in self.board.calls], ["/api/steer", "/api/archive"])
        self.assertFalse(superrun.Runner.holds_it(self.run_, "pause", [{"path": "/api/act", "body": {}}]))
        self.assertFalse(self.run_.holds_it("reopen", [{"path": "/api/super/send", "body": {"text": " "}}]))
        self.assertTrue(self.run_.holds_it("reopen", [{"path": "/api/super/send", "body": {"text": "again"}}]))

    def test_a_pause_is_pressed_at_once(self) -> None:
        self.board.table = [open_row(A)]
        self.assertEqual(self.go(f"pause {A}", [act(A, "pause")])[0]["status"], "done")
        self.assertEqual(len(self.board.calls), 1)

    def test_the_same_turn_run_again_does_not_hold_or_press_it_again(self) -> None:
        self.send()
        again = self.go(f"tell {A} to rerun", [{"kind": "send", "task": A, "text": "please rerun the load"}], turn="t1")
        self.assertEqual((again[0]["status"], len(self.lines())), ("held", 1))

    def test_a_held_press_that_fails_at_due_is_told_in_its_end_line(self) -> None:
        cid = self.send()
        self.board.answers["/api/super/send"] = {"status": "failed", "code": 200, "body": {"ok": False, "why": "asleep"}}
        self.after(11)
        self.run_.release(self.clock)
        self.assertEqual([(one["state"], one.get("why")) for one in self.lines()][-1], ("failed", "asleep"))
        results = superundo.annotate([{"cid": cid, "status": "held"}], self.lines_all())
        self.assertEqual((results[0]["status"], results[0]["said"], results[0]["undo"]["can"]), ("failed", "asleep", "none"))


class CancelTests(HoldCase):
    def test_undo_of_a_held_press_writes_undone_and_never_presses(self) -> None:
        cid = self.send()
        self.after(4)
        self.assertEqual(self.run_.undo(TOKEN, cid, "undo"), {"ok": True, "state": "undone"})
        self.assertEqual([(one["state"], one["by"]) for one in self.lines()], [("held", "super"), ("undone", "person")])
        self.after(30)
        self.assertEqual((self.run_.release(self.clock), self.board.calls), (0, []))
        self.assertEqual(self.state_of(cid), {"can": "redo", "due": "", "via": "send"})
        self.assertEqual(self.run_.undo(TOKEN, cid, "undo"), {"ok": False, "why": "already undone"})

    def test_a_cancel_after_the_press_is_refused_with_a_plain_reason(self) -> None:
        cid = self.send()
        self.after(10)
        self.run_.release(self.clock)
        self.assertEqual(self.run_.undo(TOKEN, cid, "undo"), {"ok": False, "why": "already pressed"})
        self.assertEqual(len(self.board.calls), 1)

    def test_redo_of_a_cancelled_send_holds_it_again_ten_seconds_with_a_new_cid_and_presses_it_at_due(self) -> None:
        cid = self.send()
        self.run_.undo(TOKEN, cid, "undo")
        self.after(20)
        again = self.run_.undo("other-token", cid, "redo")
        self.assertEqual(again["state"], "held")
        self.assertEqual(again["due"], "2026-11-29T14:02:39Z")
        held = [one for one in self.lines() if one["state"] == "held"][-1]
        self.assertNotEqual(held["cid"], cid)
        self.assertEqual((held["redo_of"], held["by"], held["text"]), (cid, "person", "please rerun the load"))
        self.assertEqual(self.state_of(cid), {"can": "cancel", "due": "2026-11-29T14:02:39Z", "via": ""})  # the page shows the original result, now held again
        self.after(29)
        self.assertEqual(self.run_.release(self.clock), 0)
        self.after(30)
        self.assertEqual(self.run_.release(self.clock), 1)
        self.assertEqual([(call["cid"], call["token"], call["by"], call["body"]["text"]) for call in self.board.calls], [(held["cid"], "other-token", "page", "please rerun the load")])
        self.assertEqual(self.state_of(cid), {"can": "none", "due": "", "via": ""})

    def test_a_redo_held_again_can_be_cancelled_again(self) -> None:
        cid = self.send()
        self.run_.undo(TOKEN, cid, "undo")
        self.run_.undo(TOKEN, cid, "redo")
        self.assertEqual(self.run_.undo(TOKEN, cid, "undo"), {"ok": True, "state": "undone"})
        self.after(60)
        self.assertEqual((self.run_.release(self.clock), self.board.calls), (0, []))
        self.assertEqual(self.state_of(cid)["can"], "redo")

    def test_redo_of_a_press_that_is_not_undone_is_refused(self) -> None:
        cid = self.send()
        self.assertEqual(self.run_.undo(TOKEN, cid, "redo"), {"ok": False, "why": "held"})


class ReverseTests(HoldCase):
    def done(self, items: List[Any], rows: Optional[List[Dict[str, Any]]] = None) -> str:
        self.board.table = rows or [open_row(A)]
        found = self.go("do it", items)
        self.assertEqual(found[0]["status"], "done", found)
        return found[0]["cid"]

    def test_pause_is_undone_by_resume_with_a_new_cid_by_the_person_and_redone_by_pause(self) -> None:
        cid = self.done([act(A, "pause")])
        self.assertEqual(self.state_of(cid), {"can": "undo", "due": "", "via": "resume"})
        self.assertEqual(self.run_.undo("browser-token", cid, "undo"), {"ok": True, "state": "undone"})
        reverse = self.board.calls[-1]
        self.assertEqual((reverse["path"], reverse["body"], reverse["token"], reverse["by"]), ("/api/act", {"action": "resume", "task": A, "step": "act"}, "browser-token", "page"))
        self.assertNotEqual(reverse["cid"], cid)
        lines = self.lines()[2:]
        self.assertEqual([(one["state"], one["by"], one["act"], one["undo_of"]) for one in lines], [("start", "person", "resume", cid), ("done", "person", "resume", cid)])
        self.assertEqual(self.state_of(cid), {"can": "redo", "due": "", "via": "pause"})
        self.assertEqual(superundo.annotate([{"cid": cid, "status": "done"}], self.lines_all())[0]["status"], "undone")
        self.assertEqual(self.run_.undo("browser-token", cid, "redo"), {"ok": True, "state": "done"})
        again = self.board.calls[-1]
        self.assertEqual((again["body"], again["by"]), ({"action": "pause", "task": A, "step": "act"}, "page"))
        self.assertEqual([one["redo_of"] for one in self.lines()[-2:]], [cid, cid])
        self.assertEqual(self.state_of(cid), {"can": "undo", "due": "", "via": "resume"})  # and it can be undone again

    def test_resume_close_and_accept_have_their_reverse(self) -> None:
        cid = self.done([act(A, "resume")], [open_row(A, paused_since="2026-11-01T00:00:00+00:00")])
        self.run_.undo(TOKEN, cid, "undo")
        self.assertEqual(self.board.calls[-1]["body"]["action"], "pause")
        for key in ("close", "accept"):
            self.board.calls.clear()
            one = self.done([act(A, key)], [open_row(A)])
            self.assertEqual(self.state_of(one)["via"], "reopen")
            self.assertEqual(self.run_.undo(TOKEN, one, "undo")["ok"], True)
            self.assertEqual(self.board.calls[-1]["body"], {"action": "reopen", "task": A, "step": "act"})

    def test_rename_is_undone_with_the_title_read_before_the_press_even_an_empty_one(self) -> None:
        cid = self.done([{"kind": "action", "task": A, "action": "rename", "title": "New name"}], [open_row(A, title="Old name")])
        self.assertEqual(self.lines()[0]["was"], "Old name")
        self.assertEqual(self.run_.undo(TOKEN, cid, "undo"), {"ok": True, "state": "undone"})
        self.assertEqual((self.board.calls[-1]["path"], self.board.calls[-1]["body"]), ("/api/title", {"task": A, "title": "Old name"}))
        self.board.calls.clear()
        blank = self.done([{"kind": "action", "task": A, "action": "rename", "title": "Another"}], [open_row(A, title="")])
        self.run_.undo(TOKEN, blank, "undo")
        self.assertEqual(self.board.calls[-1]["body"], {"task": A, "title": ""})

    def test_review_set_is_undone_with_the_number_the_board_answered(self) -> None:
        self.board.answers["review set"] = {"status": "done", "code": 200, "body": {"result": {"was": 2, "n": 4}}}
        cid = self.done([act(A, "review set", n=4)])
        self.assertEqual([one.get("was") for one in self.lines() if one["state"] == "done"], [2])
        self.assertEqual(self.run_.undo(TOKEN, cid, "undo")["ok"], True)
        self.assertEqual(self.board.calls[-1]["body"], {"action": "review set", "task": A, "n": 2, "step": "act"})

    def test_a_review_set_whose_old_number_was_not_told_cannot_be_undone(self) -> None:
        cid = self.done([act(A, "review set", n=4)])
        self.assertEqual((self.state_of(cid)["can"], self.run_.undo(TOKEN, cid, "undo")), ("none", {"ok": False, "why": "none"}))

    def test_task_link_is_undone_by_taking_the_runner_off(self) -> None:
        self.board.table = [open_row(A)]
        found = self.go("link", [{"kind": "action", "task": A, "action": "task link", "ref": "ado:1"}])
        cid = found[0]["cid"]
        self.assertEqual((found[0]["status"], self.state_of(cid)["via"]), ("done", "task link off"))
        self.assertEqual(self.run_.undo(TOKEN, cid, "undo")["ok"], True)
        self.assertEqual(self.board.calls[-1]["body"], {"action": "task link", "task": A, "env": "ado:1", "runner": "off", "step": "act"})

    def test_a_reverse_the_board_refuses_is_told_with_its_reason_and_the_press_stays_done(self) -> None:
        cid = self.done([act(A, "pause")])
        self.board.answers["resume"] = {"status": "failed", "code": 409, "body": {"error": "the task is not paused"}}
        self.assertEqual(self.run_.undo(TOKEN, cid, "undo"), {"ok": False, "why": "the task is not paused"})
        self.assertEqual(self.state_of(cid)["can"], "undo")

    def test_what_cannot_be_taken_back_says_none(self) -> None:
        self.board.table = [open_row(A, state="working", chat={"bound": True, "state": "idle"})]
        for key in ("stop", "compact"):
            found = self.go(f"{key}", [act(A, key)])
            self.assertEqual(found[0]["status"], "done")
            self.assertEqual((self.state_of(found[0]["cid"])["can"], self.run_.undo(TOKEN, found[0]["cid"], "undo")), ("none", {"ok": False, "why": "none"}))
        self.assertEqual(superundo.can_of(None)["can"], "none")

    def test_autorun_off_is_a_form_for_the_page_not_a_reverse_here(self) -> None:
        self.board.table = [open_row(A, autorun=True)]
        found = self.go("stop the autorun", [act(A, "autorun off")])
        self.assertEqual(found[0]["status"], "done")
        self.assertEqual(self.state_of(found[0]["cid"]), {"can": "form", "due": "", "via": "autorun on"})
        self.assertEqual(self.run_.undo(TOKEN, found[0]["cid"], "undo"), {"ok": False, "why": "none"})

    def test_unknown_cid_unpaired_and_a_bad_op(self) -> None:
        self.board.table = [open_row(A)]
        self.assertEqual(self.run_.undo(TOKEN, "c-0000000000000000", "undo"), {"ok": False, "why": "unknown"})
        self.assertEqual(self.run_.undo(TOKEN, None, "undo"), {"ok": False, "why": "unknown"})
        self.assertEqual(self.run_.undo(TOKEN, "c-0000000000000000", "nope"), {"ok": False, "why": "op"})
        self.assertEqual(self.run_.undo("", "c-0000000000000000", "undo"), {"ok": False, "why": "unpaired"})


class RestartTests(HoldCase):
    def test_a_press_held_when_the_board_stopped_is_expired_at_the_next_start_and_never_pressed(self) -> None:
        cid = self.send()
        later = superrun.Runner(self.root, self.board.press, self.board.rows, served=lambda: SERVED, now=lambda: self.clock, sleep=lambda seconds: None)
        self.assertEqual(later.expire(), 1)
        self.assertEqual([(one["state"], one.get("why")) for one in self.lines()], [("held", None), ("expired", "board restarted")])
        self.after(60)
        self.assertEqual((later.release(self.clock), later.waiting(), self.board.calls), (0, False, []))
        self.assertEqual(later.expire(), 0)  # once
        self.assertEqual(self.state_of(cid), {"can": "none", "due": "", "via": ""})
        self.assertEqual(superundo.annotate([{"cid": cid, "status": "held"}], self.lines_all())[0]["status"], "expired")
        self.assertEqual(later.undo(TOKEN, cid, "undo"), {"ok": False, "why": "none"})

    def test_a_pressed_one_is_not_expired_and_a_held_redo_that_expires_can_be_redone_again(self) -> None:
        cid = self.send()
        self.after(10)
        self.run_.release(self.clock)
        self.assertEqual(self.run_.expire(), 0)
        other = self.send_again()
        self.run_.undo(TOKEN, other, "undo")
        self.run_.undo(TOKEN, other, "redo")
        self.assertEqual(self.run_.expire(), 1)  # the redo's hold
        self.assertEqual(self.state_of(other)["can"], "redo")

    def send_again(self) -> str:
        found = self.go(f"tell {A} to rerun again", [{"kind": "send", "task": A, "text": "again please"}])
        return found[0]["cid"]


class BrainTests(HoldCase):
    def test_the_brain_presses_what_is_due_in_its_tick_and_keeps_looking_until_then(self) -> None:
        brain = superbrain.Brain(self.root, FakeLink(), self.board.rows, now=lambda: DAY, threaded=False)
        brain.release, brain.holding = self.run_.release, self.run_.waiting
        self.assertFalse(brain.held_now())
        cid = self.send()
        self.assertTrue(brain.held_now())
        self.assertTrue(brain.pending(brain.load()))
        brain.tick()
        self.assertEqual(self.board.calls, [])
        self.after(10)
        brain.tick()
        self.assertEqual([call["cid"] for call in self.board.calls], [cid])
        self.assertFalse(brain.pending(brain.load()))

    def test_talk_shows_undo_on_the_results_worked_out_from_the_journal(self) -> None:
        cid = self.send()
        did = {"turn-1": [{"cid": cid, "status": "held", "n": 0}, {"cid": "c-1111111111111111", "status": "", "n": 1}]}
        brain = superbrain.Brain(self.root, FakeLink(), self.board.rows, now=lambda: MOMENT, threaded=False)
        shown = brain.undoable(did)["turn-1"]
        self.assertEqual((shown[0]["status"], shown[0]["undo"]), ("held", {"can": "cancel", "due": "2026-11-29T14:02:19Z", "via": ""}))
        self.assertEqual((shown[1]["status"], shown[1]["undo"]["can"]), ("", "none"))
        self.run_.undo(TOKEN, cid, "undo")
        self.assertEqual(brain.undoable(did)["turn-1"][0]["undo"]["can"], "redo")
        self.assertEqual(brain.undoable(did)["turn-1"][0]["status"], "undone")
        self.assertEqual(superbrain.results_of([{"cid": cid, "status": "held", "undo": {"can": "cancel"}, "due": "x"}]), [{"cid": cid, "status": "held"}])  # `undo` is never kept: it is worked out each time


class EndpointTests(ActsCase):
    def setUp(self) -> None:
        super().setUp()
        self.board = self.boards[0]

    def call(self, body: Dict[str, Any]) -> Any:
        status, data, _ = self.post("/api/super/undo", body)
        return status, {key: value for key, value in data.items() if key != "language"}  # the board adds the language to every answer

    def test_the_endpoint_needs_a_paired_browser_and_answers_for_an_unknown_cid(self) -> None:
        status, _data, _ = self.request("POST", "/api/super/undo", {"cid": "c-0123456789abcdef", "op": "undo"})
        self.assertEqual(status, 403)
        self.assertEqual(self.call({"cid": "c-0123456789abcdef", "op": "undo"}), (200, {"ok": False, "why": "unknown"}))
        self.assertEqual(self.call({"cid": "c-0123456789abcdef", "op": "x"}), (200, {"ok": False, "why": "op"}))

    def test_a_pause_pressed_by_super_is_undone_and_redone_through_the_endpoint_as_the_persons_press(self) -> None:
        name = boardserve.Board.row_name(TASK)
        cid = superexec.cid_of("turn-x", 0)
        reply = "Putting it aside.\n<harness-proposals>" + json.dumps([{"kind": "action", "action": "pause", "task": name}]) + "</harness-proposals>"
        found = self.board.super_run.run("turn-x", "ask", "pause it", reply, token=self.token())
        self.assertEqual((found[0]["cid"], found[0]["status"]), (cid, "done"))
        paused = lambda: bool(next(row for row in self.board.rows()["rows"] if row["name"] == name).get("paused_since"))  # noqa: E731
        self.assertTrue(paused())
        self.assertEqual(self.call({"cid": cid, "op": "undo"}), (200, {"ok": True, "state": "undone"}))
        self.assertFalse(paused())
        self.assertEqual(self.call({"cid": cid, "op": "redo"}), (200, {"ok": True, "state": "done"}))
        self.assertTrue(paused())
        lines = [line for line in superjournal.read(self.root, superhome.local_day(superhome.now()))["lines"] if line["kind"] == "did"]
        self.assertEqual([(line["state"], line["by"], line.get("undo_of") or line.get("redo_of") or "") for line in lines[2:]], [("start", "person", cid), ("done", "person", cid), ("start", "person", cid), ("done", "person", cid)])
        self.assertEqual(self.board.super_run.undo(self.token(), cid, "undo")["ok"], True)

    def test_a_board_starting_with_a_held_line_of_today_expires_it(self) -> None:
        name = boardserve.Board.row_name(TASK)
        superjournal.append(self.root, "did", moment=superhome.now(), state="held", by="super", task=name, act="send", cid="c-00000000000000aa", due="2026-11-29T14:02:19Z")
        self.assertEqual(self.board.super_run.expire(), 1)
        self.assertEqual([line["state"] for line in superjournal.read(self.root, superhome.local_day(superhome.now()))["lines"]][-1], "expired")


class PackTests(unittest.TestCase):
    def test_the_calls_are_kept_without_the_text_and_come_back_with_it(self) -> None:
        calls = [{"path": "/api/act", "body": {"action": "resume", "task": A}, "wait": "unpaused"}, {"path": "/api/super/send", "body": {"text": "hello", "new_chat": True, "task": A}}]
        line = {"calls": superundo.pack(calls, "hello"), "text": "hello"}
        self.assertNotIn("hello", line["calls"].replace('"text"', ""))
        self.assertEqual(superundo.unpack(line), [{"path": "/api/act", "body": {"action": "resume", "task": A}, "wait": "unpaused"}, {"path": "/api/super/send", "body": {"text": "hello", "new_chat": True, "task": A}}])

    def test_a_damaged_or_too_long_line_gives_nothing(self) -> None:
        self.assertIsNone(superundo.unpack({"calls": "{not json"}))
        self.assertIsNone(superundo.unpack({"calls": '[{"path":"/x","body":{},"t":1}]'}))  # the text is gone
        self.assertIsNone(superundo.unpack({}))
        self.assertEqual(superundo.pack([{"path": "/x", "body": {"task": "x" * 2000}}]), "")


if __name__ == "__main__":
    unittest.main()


class ArchivedSinceTests(unittest.TestCase):
    """Lab run 2026-11-30: "accept, then archive" left an Undo on the accept row, and a reopen of an archived task has nothing to reopen."""

    @staticmethod
    def pressed(task: str, act: str, cid: str) -> List[Dict[str, Any]]:
        return [{"kind": "did", "state": "start", "by": "super", "task": task, "act": act, "cid": cid}, {"kind": "did", "state": "done", "by": "super", "task": task, "act": act, "cid": cid}]

    def test_an_accept_can_be_undone_until_the_task_is_archived(self) -> None:
        lines = self.pressed("t-one", "accept", "c-1")
        self.assertEqual(superundo.annotate([{"cid": "c-1", "status": "done"}], lines)[0]["undo"]["can"], "undo")
        lines += self.pressed("t-one", "archive", "c-2")
        self.assertEqual(superundo.annotate([{"cid": "c-1", "status": "done"}], lines)[0]["undo"]["can"], "none")
        lines += self.pressed("t-two", "close", "c-3")
        self.assertEqual(superundo.annotate([{"cid": "c-3", "status": "done"}], lines)[0]["undo"]["can"], "undo")  # another task's archive does not count
