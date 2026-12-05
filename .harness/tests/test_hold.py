"""1.9.2 (N5): the person's decisions are held on the board for a few seconds and the page can take them back (`boardacts.hold_seconds`, `superrun.Runner.hold_call / cancel_held / extend_held / held_list`, `Board.hold`, `/api/cancel`, `/api/extend`, `/api/held`), and Today offers the Undo of what the person pressed (F10)."""

from __future__ import annotations

import json
import threading
import time
import unittest
from datetime import timedelta
from typing import Any, Dict, List
from unittest import mock

import support  # noqa: F401 - puts the engine on the path
from support import HarnessTestCase

from core import config, messages
from modules.task import boardacts, boardserve, superday, superhome, superjournal, superrun, superundo
from taskcase import TASK
from test_boardacts import ActsCase, wait_for
from test_superexec import SAME, A, B, open_row
from test_superrun import MOMENT, TOKEN, DONE, FakeBoard

PAUSE = {"action": "pause", "task": A, "step": "act"}


def cid_of(number: int) -> str:
    return "c-%016x" % number


class ByBoard(FakeBoard):
    def press(self, token: str, path: str, body: Dict[str, Any], cid: str, wait: float = 150.0, by: str = "super") -> Dict[str, Any]:
        found = super().press(token, path, body, cid, wait)
        self.calls[-1]["by"] = by
        return found


class HoldCase(HarnessTestCase):
    """The runner with a clock the test moves and a board that records what it is asked to press."""

    def setUp(self) -> None:
        super().setUp()
        self.board = ByBoard()
        self.board.table = [dict(open_row(A), reopen=SAME), open_row(B)]
        self.clock = MOMENT
        self.events: List[Any] = []
        self.runner = superrun.Runner(self.root, self.board.press, self.board.rows, served=lambda: [], now=lambda: self.clock, sleep=lambda seconds: None)
        self.runner.on_event = lambda state, job, **more: self.events.append((state, job["cid"], more))
        self.runner.state_of = lambda cid: ""

    def after(self, seconds: float) -> None:
        self.clock = MOMENT + timedelta(seconds=seconds)

    def hold(self, number: int, task: str = A, action: str = "pause", seconds: float = 10.0, path: str = "/api/act", **more: Any) -> Dict[str, Any]:
        body = dict(PAUSE, action=action, task=task, **more) if path == "/api/act" else dict({"task": task}, **more)
        found = self.runner.hold_call(TOKEN, action, path, body, cid_of(number), seconds)
        assert found is not None
        return found

    def lines(self) -> List[Dict[str, Any]]:
        return [one for one in superjournal.read(self.root, superhome.local_day(MOMENT))["lines"] if one["kind"] == "did"]

    def states(self, number: int) -> List[str]:
        return [one["state"] for one in self.lines() if one["cid"] == cid_of(number)]


class HoldTests(HoldCase):
    def test_a_decision_is_held_with_its_due_time_and_pressed_once_at_due_with_the_same_cid(self) -> None:
        found = self.hold(1)
        self.assertEqual((found["accepted"], found["cid"], found["due"], found["left"]), (True, cid_of(1), "2026-11-29T14:02:19Z", 10.0))
        line = self.lines()[0]
        self.assertEqual((line["state"], line["by"], line["act"], line["cid"], line["due"]), ("held", "person", "pause", cid_of(1), "2026-11-29T14:02:19Z"))
        self.assertNotIn(TOKEN, json.dumps(self.lines()))
        self.assertEqual(self.board.calls, [])
        self.assertEqual([one[0] for one in self.events], ["held"])
        self.after(9.9)
        self.assertEqual((self.runner.release(self.clock), self.board.calls), (0, []))
        self.after(10)
        self.assertEqual(self.runner.release(self.clock), 1)
        self.assertEqual([(call["path"], call["cid"], call["by"], call["body"]) for call in self.board.calls], [("/api/act", cid_of(1), "page", PAUSE)])  # no `cid` or `hold` in the body: the call is the page's own
        self.assertEqual(self.states(1), ["held", "start", "done"])
        self.assertEqual(self.runner.release(self.clock), 0)  # once
        self.assertEqual(len(self.board.calls), 1)

    def test_a_press_of_the_person_that_ran_is_owned_so_the_board_does_not_journal_it_twice(self) -> None:
        self.hold(1)
        self.after(10)
        self.runner.release(self.clock)
        self.assertTrue(self.runner.owns(cid_of(1)))

    def test_a_repeat_of_the_post_gets_the_same_answer_and_no_second_hold(self) -> None:
        first = self.hold(1)
        self.after(3)
        again = self.runner.repeat(cid_of(1))
        self.assertEqual((again["accepted"], again["due"]), (True, first["due"]))
        self.assertEqual(again["left"], 7.0)
        self.assertEqual(len(self.lines()), 1)
        self.assertIsNone(self.runner.repeat(cid_of(2)))

    def test_nothing_is_held_without_a_token_a_hold_time_or_a_journal_and_never_more_than_the_cap(self) -> None:
        call = (PAUSE["action"], "/api/act", dict(PAUSE), cid_of(1))
        self.assertIsNone(self.runner.hold_call("", *call, 10))
        self.assertIsNone(self.runner.hold_call(TOKEN, *call, 0))
        self.assertIsNone(self.runner.hold_call(TOKEN, "pause", "/api/act", dict(PAUSE), "not-a-cid", 10))
        with mock.patch.object(superjournal, "append", lambda *a, **k: False):
            self.assertIsNone(self.runner.hold_call(TOKEN, *call, 10))  # no line, no hold: the caller presses it at once, the person's press is never refused for it
        self.assertFalse(self.runner.waiting())
        for number in range(superrun.MAX_HELD):
            self.hold(100 + number, task="t%d" % number)
        self.assertIsNone(self.runner.hold_call(TOKEN, *call, 10))

    def test_the_press_that_a_hold_waits_for_is_judged_as_any_other_so_a_refusal_is_not_applied_at_due(self) -> None:
        self.hold(1)
        self.board.answers["pause"] = {"status": "not-applied", "code": 409, "body": {"error": "it is paused already"}}
        self.after(10)
        self.runner.release(self.clock)
        self.assertEqual(self.states(1), ["held", "start", "not-applied"])

    def test_a_board_that_does_not_take_the_call_at_due_tells_the_page_failed_not_silence(self) -> None:
        self.hold(1)
        self.board.answers["pause"] = {"status": "busy", "code": 0, "body": {}}
        self.after(10)
        self.runner.release(self.clock)
        self.assertEqual(self.events[-1][0], "failed")
        self.assertEqual(self.events[-1][2]["why"], "busy")
        self.hold(2)
        self.board.answers["pause"] = {"status": "unpaired", "code": 0, "body": {}}
        self.after(20)
        self.runner.release(self.clock)
        self.assertEqual(self.events[-1][2]["why"], "unpaired")


class CancelTests(HoldCase):
    def test_a_cancel_before_due_runs_nothing_writes_undone_and_tells_every_page(self) -> None:
        self.hold(1)
        self.after(4)
        found = self.runner.cancel_held(cid_of(1))
        self.assertEqual((found["ok"], found["state"]), (True, "cancelled"))
        self.assertEqual(self.states(1), ["held", "undone"])
        self.assertEqual(self.events[-1][:2], ("cancelled", cid_of(1)))
        self.after(60)
        self.assertEqual((self.runner.release(self.clock), self.board.calls), (0, []))
        self.assertFalse(self.runner.waiting())
        self.assertEqual(self.runner.repeat(cid_of(1)), {"accepted": True, "cid": cid_of(1), "cancelled": True})  # the post sent twice is not held again
        self.assertEqual(self.runner.cancel_held(cid_of(1))["state"], "cancelled")  # a second Undo is the same word

    def test_the_race_at_due_exactly_one_of_the_cancel_and_the_release_takes_the_call(self) -> None:
        both = {"cancel": 0, "ran": 0}
        for number in range(1, 61):
            self.hold(number)
        self.after(10)
        barrier = threading.Barrier(2)
        answers: Dict[int, Dict[str, Any]] = {}

        def cancel(number: int) -> None:
            barrier.wait()
            answers[number] = self.runner.cancel_held(cid_of(number))

        for number in range(1, 61):
            barrier.reset()
            thread = threading.Thread(target=cancel, args=(number,))
            thread.start()
            barrier.wait()
            self.runner.release(self.clock)
            thread.join(5)
        ran = {call["cid"] for call in self.board.calls}
        for number in range(1, 61):
            cancelled = answers[number].get("ok") is True
            did = cid_of(number) in ran
            self.assertNotEqual(cancelled, did, (number, answers[number]))  # never both, never neither
            both["cancel" if cancelled else "ran"] += 1
            if not cancelled:
                self.assertEqual(answers[number]["why"], "too-late")
                self.assertIn(answers[number]["state"], ("running", "done"))
        self.assertEqual(len(self.board.calls), both["ran"])
        self.assertEqual(sum(both.values()), 60)

    def test_a_cancel_while_the_press_is_running_is_too_late_and_says_running(self) -> None:
        self.hold(1)
        seen: List[Dict[str, Any]] = []
        original = self.board.press

        def slow(*args: Any, **kwargs: Any) -> Dict[str, Any]:
            seen.append(self.runner.cancel_held(cid_of(1)))  # the person's Undo arrives while the board is working it out
            return original(*args, **kwargs)

        self.runner.press = slow
        self.after(10)
        self.runner.release(self.clock)
        self.assertEqual((seen[0]["ok"], seen[0]["why"], seen[0]["state"]), (False, "too-late", "running"))
        self.assertEqual(self.states(1), ["held", "start", "done"])

    def test_too_late_after_it_ran_says_whether_a_reverse_exists_for_the_page_to_point_to_today(self) -> None:
        self.hold(1, action="pause")
        self.hold(2, action="stop", path="/api/stop")
        self.hold(3, task=B, action="accept")
        self.after(10)
        self.runner.release(self.clock)
        found = self.runner.cancel_held(cid_of(1))
        self.assertEqual((found["ok"], found["why"], found["reverse"], found["via"]), (False, "too-late", True, "resume"))
        final = self.runner.cancel_held(cid_of(2))
        self.assertEqual((final["why"], final["reverse"]), ("too-late", False))  # a stop cannot be taken back
        self.assertEqual(self.runner.cancel_held(cid_of(3))["reverse"], False)  # B has no `reopen` in its row: a reopen is not known to be safe

    def test_a_close_that_the_row_says_reopens_the_same_has_a_reverse(self) -> None:
        self.hold(1, action="accept")
        self.after(10)
        self.runner.release(self.clock)
        self.assertEqual(self.runner.cancel_held(cid_of(1))["via"], "reopen")

    def test_a_cancel_of_a_call_the_acts_layer_ran_without_a_hold_is_too_late_not_cancelled(self) -> None:
        self.runner.state_of = lambda cid: "done"  # hold 0 or an old page: it was pressed at once and no journal line says so
        found = self.runner.cancel_held(cid_of(9))
        self.assertEqual((found["ok"], found["why"], found["state"], found["reverse"]), (False, "too-late", "done", False))

    def test_a_cancel_nothing_knows_yet_is_remembered_so_the_post_that_follows_it_is_not_run(self) -> None:
        found = self.runner.cancel_held(cid_of(5))
        self.assertEqual((found["ok"], found["state"], found["early"]), (True, "cancelled", True))
        self.assertEqual(self.runner.repeat(cid_of(5)), {"accepted": True, "cid": cid_of(5), "cancelled": True})
        self.assertEqual(self.runner.cancel_held("junk"), {"ok": False, "why": "cid"})

    def test_the_super_agents_endpoint_cancels_a_person_hold_the_same_way(self) -> None:
        self.hold(1)
        self.assertEqual(self.runner.undo(TOKEN, cid_of(1), "undo"), {"ok": True, "state": "undone"})
        self.assertEqual(self.events[-1][:2], ("cancelled", cid_of(1)))
        self.assertEqual(self.board.calls, [])


class ExtendTests(HoldCase):
    def test_extend_moves_the_due_time_never_earlier_and_the_card_gets_the_new_one(self) -> None:
        self.hold(1)
        self.after(8)
        found = self.runner.extend_held(cid_of(1), 10)
        self.assertEqual((found["ok"], found["due"], found["left"]), (True, "2026-11-29T14:02:27Z", 10.0))
        self.assertEqual(self.events[-1][0], "held")
        self.assertEqual(self.events[-1][2]["due"], "2026-11-29T14:02:27Z")
        self.after(9)
        self.assertEqual(self.runner.extend_held(cid_of(1), 1)["due"], "2026-11-29T14:02:27Z")  # a short one does not bring it forward
        self.after(10)
        self.assertEqual((self.runner.release(self.clock), self.board.calls), (0, []))  # past the old due, not the new
        self.after(18)
        self.assertEqual(self.runner.release(self.clock), 1)

    def test_extend_exact_brings_the_due_time_back_to_what_the_page_counted(self) -> None:
        """1.9.5 (U-b): while the pointer rests the board keeps 2 s of margin; when it leaves, the page asks for exactly what is left and the board's due time comes back (it is never before the call it waits for)."""
        self.hold(1)
        self.runner.extend_held(cid_of(1), 12)  # resting: what is left and a margin
        found = self.runner.extend_held(cid_of(1), 4.3, True)
        self.assertEqual((found["ok"], found["left"]), (True, 4.3))
        self.assertEqual(self.runner.extend_held(cid_of(1), 1)["left"], 4.3)  # not exact: still never earlier

    def test_extend_is_capped_by_the_most_one_call_adds_and_by_the_life_of_the_hold(self) -> None:
        self.hold(1)
        self.assertEqual(self.runner.extend_held(cid_of(1), 500)["left"], superrun.EXTEND_MAX)
        for second in range(20, 400, 20):  # the pointer rests on the card for a long time
            self.after(second)
            self.runner.extend_held(cid_of(1), 500)
        due = [held for held in self.runner.held_list()][0]["due"]
        self.assertEqual(due, (MOMENT + timedelta(seconds=superrun.LIFE)).strftime("%Y-%m-%dT%H:%M:%SZ"))
        self.assertEqual(self.runner.extend_held(cid_of(1), True)["ok"], True)  # a bool is no number: the call's own hold time

    def test_extend_of_a_call_that_ran_or_was_taken_back_or_is_unknown_is_too_late(self) -> None:
        self.hold(1)
        self.hold(2, task=B)
        self.runner.cancel_held(cid_of(2))
        self.after(10)
        self.runner.release(self.clock)
        for number in (1, 2, 3):
            self.assertEqual(self.runner.extend_held(cid_of(number), 5), {"ok": False, "why": "too-late", "cid": cid_of(number)})
        self.assertEqual(self.runner.extend_held("junk", 5), {"ok": False, "why": "cid"})


class QueueTests(HoldCase):
    def test_two_decisions_on_one_task_queue_the_second_is_never_due_before_the_first_and_they_run_in_order(self) -> None:
        first = self.hold(1, action="confirm-req", seconds=10)
        self.after(4)
        second = self.hold(2, action="close", path="/api/close", seconds=10)
        self.assertEqual(second["behind"], cid_of(1))
        self.assertGreaterEqual(second["due"], first["due"])
        self.after(9.9)
        self.runner.release(self.clock)
        self.assertEqual(self.board.calls, [])
        self.after(14)
        self.runner.release(self.clock)
        self.assertEqual([call["cid"] for call in self.board.calls], [cid_of(1), cid_of(2)])

    def test_extending_the_first_moves_the_one_behind_it_so_the_order_holds(self) -> None:
        self.hold(1)
        self.after(2)
        self.hold(2, action="close", path="/api/close")
        self.after(9)
        self.runner.extend_held(cid_of(1), 30)
        held = {one["cid"]: one["due"] for one in self.runner.held_list()}
        self.assertGreaterEqual(held[cid_of(2)], held[cid_of(1)])
        self.assertEqual([event[1] for event in self.events[-2:]], [cid_of(1), cid_of(2)])  # both cards hear the new time

    def test_cancelling_the_first_cancels_the_queue_behind_it_and_says_how_many(self) -> None:
        self.hold(1)
        self.hold(2, action="close", path="/api/close")
        self.hold(3, action="resume")
        other = self.hold(4, task=B)  # another task: its own line
        self.assertNotIn("behind", other)
        found = self.runner.cancel_held(cid_of(1))
        self.assertEqual((found["ok"], found["queued"]), (True, [cid_of(2), cid_of(3)]))
        cancelled = [event for event in self.events if event[0] == "cancelled"]
        self.assertEqual([event[1] for event in cancelled], [cid_of(1), cid_of(2), cid_of(3)])
        self.assertEqual(cancelled[1][2], {"queue_of": cid_of(1)})
        self.assertEqual([held["cid"] for held in self.runner.held_list()], [cid_of(4)])
        self.after(20)
        self.runner.release(self.clock)
        self.assertEqual([call["cid"] for call in self.board.calls], [cid_of(4)])

    def test_cancelling_the_one_behind_leaves_the_first(self) -> None:
        self.hold(1)
        self.hold(2, action="close", path="/api/close")
        self.assertEqual(self.runner.cancel_held(cid_of(2))["ok"], True)
        self.assertEqual([held["cid"] for held in self.runner.held_list()], [cid_of(1)])

    def test_when_the_first_has_already_run_the_second_stands_alone(self) -> None:
        self.hold(1)
        self.after(5)
        self.hold(2, action="close", path="/api/close")
        self.after(10)
        self.runner.release(self.clock)  # the first runs; the second is due at 15
        self.assertEqual([call["cid"] for call in self.board.calls], [cid_of(1)])
        self.assertEqual(self.runner.cancel_held(cid_of(2))["ok"], True)


class RestartTests(HoldCase):
    def test_a_held_decision_of_a_board_that_stopped_is_expired_never_pressed_and_listed_for_the_page(self) -> None:
        self.hold(1)
        self.hold(2, task=B)
        self.runner.cancel_held(cid_of(2))
        fresh = superrun.Runner(self.root, self.board.press, self.board.rows, served=lambda: [], now=lambda: self.clock, sleep=lambda seconds: None)
        self.assertEqual(fresh.expire(), 1)
        self.assertEqual(self.states(1), ["held", "expired"])
        self.assertEqual([(one["cid"], one["by"], one["act"]) for one in fresh.expired], [(cid_of(1), "person", "pause")])
        self.after(60)
        self.assertEqual((fresh.release(self.clock), self.board.calls), (0, []))
        self.assertEqual(fresh.cancel_held(cid_of(1)), {"ok": False, "why": "expired", "cid": cid_of(1)})
        board = mock.Mock()
        board.super_run = fresh
        found = boardserve.Board.hold_held(board)
        self.assertEqual((found["held"], [one["cid"] for one in found["expired"]]), ([], [cid_of(1)]))
        self.assertEqual(found["expired"][0]["text"], messages.text("hold.expired"))


class HoldSecondsTests(HarnessTestCase):
    def policy(self, seconds: Any) -> None:
        path = config.override_path(self.root, "task")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"board": {"decision_hold_seconds": seconds}}), encoding="utf-8")

    def test_the_page_asks_with_hold_and_the_policy_is_the_default_and_the_cap(self) -> None:
        body = dict(PAUSE, action="accept")
        self.assertEqual(boardacts.hold_seconds(self.root, "/api/act", dict(body)), 0.0)  # no `hold`: today's behaviour
        self.assertEqual(boardacts.hold_seconds(self.root, "/api/act", dict(body, hold=True)), 5.0)
        self.assertEqual(boardacts.hold_seconds(self.root, "/api/act", dict(body, hold=3)), 3.0)
        self.assertEqual(boardacts.hold_seconds(self.root, "/api/act", dict(body, hold=99)), 5.0)
        for odd in (0, False, None, -1, "5", float("nan"), [1]):
            self.assertEqual(boardacts.hold_seconds(self.root, "/api/act", dict(body, hold=odd)), 0.0, odd)

    def test_the_policy_key_zero_switches_it_off_and_a_longer_one_is_the_cap(self) -> None:
        self.policy(0)
        self.assertEqual(boardacts.hold_seconds(self.root, "/api/act", dict(PAUSE, action="accept", hold=True)), 0.0)
        self.policy(25)
        self.assertEqual(boardacts.hold_seconds(self.root, "/api/act", dict(PAUSE, action="accept", hold=True)), 25.0)
        self.assertEqual(boardacts.hold_seconds(self.root, "/api/act", dict(PAUSE, action="accept", hold=40)), 25.0)
        self.policy(-3)  # nonsense is the default, as every board setting
        self.assertEqual(boardacts.hold_seconds(self.root, "/api/act", dict(PAUSE, action="accept", hold=True)), 5.0)

    def test_only_the_decisions_of_the_table_are_held(self) -> None:
        held = [("/api/act", {"action": name}) for name in boardacts.HOLD_ACTS] + [(path, {}) for path in boardacts.HOLD_PATHS] + [("/api/send", {"kind": "go"})]
        for path, data in held:
            self.assertGreater(boardacts.hold_seconds(self.root, path, dict(data, hold=True)), 0, (path, data))
        not_held = [("/api/steer", {}), ("/api/queue", {}), ("/api/send", {"kind": "answer"}), ("/api/void", {}), ("/api/title", {}), ("/api/setting", {}), ("/api/draft", {}), ("/api/act", {"action": "review set"}),
                    ("/api/act", {"action": "test runner"}), ("/api/act", {"action": "task link"}), ("/api/unqueue", {}),
                    # 1.9.5: what the person can take back with the opposite button, or what must not run on for the hold, is done at once
                    ("/api/stop", {}), ("/api/act", {"action": "pause"}), ("/api/act", {"action": "resume"}), ("/api/act", {"action": "offwork"}), ("/api/act", {"action": "onwork"}), ("/api/act", {"action": "reopen"}),
                    ("/api/act", {"action": "review extend"}), ("/api/act", {"action": "review dismiss"}), ("/api/act", {"action": "task allow"}), ("/api/undo", {}), ("/api/autorun/stop", {}), ("/api/close", {"step": "preview"})]
        for path, data in not_held:
            self.assertEqual(boardacts.hold_seconds(self.root, path, dict(data, hold=True)), 0.0, (path, data))

    def test_the_policy_file_and_its_schema_know_the_key(self) -> None:
        from modules.task import policy
        shipped = json.loads((support.REPO / ".harness" / "policies" / "task.json").read_text(encoding="utf-8"))
        self.assertEqual(shipped["board"]["decision_hold_seconds"], 5)
        policy.validate_policy(shipped)
        for bad in (-1, 61, "10"):
            with self.assertRaises(Exception):
                policy.validate_policy({"board": {"decision_hold_seconds": bad}})


class HeldPause:
    """1.9.5: Pause and Resume are no longer held, but the served hold tests need a held act whose reverse is known: the board's list gets them for the test."""

    def setUp(self) -> None:  # type: ignore[override]
        patcher = mock.patch.object(boardacts, "HOLD_ACTS", boardacts.HOLD_ACTS + ("pause", "resume"))
        patcher.start()
        self.addCleanup(patcher.stop)
        super().setUp()  # type: ignore[misc]


class Ended(ActsCase):
    def outcome(self, cid: str = cid_of(1)) -> Dict[str, Any]:
        """How the call ended (`held` and `accepted` are not an end)."""
        self.assertTrue(wait_for(lambda: any(line.get("cid") == cid and line.get("state") in ("done", "failed", "not-applied", "cancelled") for line in self.told)), self.told)
        self.assertTrue(wait_for(lambda: cid not in self.boards[0].super_run.pressing and self.boards[0].acts.state_of(cid) in ("done", "failed", "not-applied") or any(line.get("cid") == cid and line.get("state") == "cancelled" for line in self.told)), self.told)  # the board has put the call away too
        return [line for line in self.told if line.get("cid") == cid and line.get("state") in ("done", "failed", "not-applied", "cancelled")][-1]

    def board_acts(self) -> Any:
        return self.boards[0].acts


class ServedHoldTests(HeldPause, Ended):
    """The real server: the post is answered `held`, the events come, and the call is worked out at its due time."""

    def setUp(self) -> None:
        super().setUp()
        self.tabs: List[str] = [self.pair()]

    def hold(self, cid: str = "", seconds: Any = 0.6, action: str = "pause", **more: Any) -> Any:
        return self.post("/api/act", dict({"action": action, "task": TASK, "step": "act", "cid": cid or cid_of(1), "hold": seconds}, **more))

    def lines_of(self, cid: str) -> List[Dict[str, Any]]:
        return [line for line in self.told if line.get("cid") == cid]

    def other_tab(self) -> str:
        self.boards[0].new_code("")
        code = next(iter(self.boards[0].live_codes))
        status, _data, headers = self.request("POST", "/api/pair", {"code": code})
        self.assertEqual(status, 200)
        return headers["Set-Cookie"].split(";")[0]

    def test_a_held_decision_is_answered_at_once_with_its_due_announced_and_worked_out_at_due(self) -> None:
        started = time.monotonic()
        status, data, _ = self.hold()
        self.assertEqual((status, data["accepted"], data["cid"]), (200, True, cid_of(1)))
        self.assertTrue(data["due"].endswith("Z"))
        self.assertAlmostEqual(data["left"], 0.6, delta=0.15)
        self.assertLess(time.monotonic() - started, 0.5)  # the post did not wait for the hold
        self.assertEqual([line["state"] for line in self.lines_of(cid_of(1))], ["held"])
        held = self.lines_of(cid_of(1))[0]
        self.assertEqual((held["task"], held["action"], held["class"], held["by"], held["due"]), (TASK, "pause", 3, "page", data["due"]))
        self.assertEqual(self.boards[0].acts.state_of(cid_of(1)), "")  # nothing is running
        line = self.outcome(cid_of(1))
        self.assertEqual(line["state"], "done")
        self.assertEqual([one["state"] for one in self.lines_of(cid_of(1))], ["held", "accepted", "done"])
        self.assertGreaterEqual(time.monotonic() - started, 0.5)
        self.assertIn(cid_of(1), self.board_acts().cids_of(boardserve.Board.row_name(TASK)))  # the row of the task names the call, as for any call

    def test_the_hold_thread_ends_when_nothing_is_held_and_a_later_hold_starts_it_again(self) -> None:
        self.hold(cid_of(1), 0.3)
        self.outcome(cid_of(1))
        board = self.boards[0]
        self.assertTrue(wait_for(lambda: board.hold_thread is None))
        status, data, _ = self.hold(cid_of(2), 0.3, action="resume")
        self.assertEqual(status, 200)
        self.assertEqual(self.outcome(cid_of(2))["state"], "done")

    def test_a_cancel_before_due_runs_nothing(self) -> None:
        self.hold(seconds=1.5)
        status, data, _ = self.post("/api/cancel", {"cid": cid_of(1)})
        self.assertEqual((status, data["ok"], data["state"]), (200, True, "cancelled"))
        self.assertEqual([line["state"] for line in self.lines_of(cid_of(1))], ["held", "cancelled"])
        time.sleep(1.8)
        self.assertEqual([line["state"] for line in self.lines_of(cid_of(1))], ["held", "cancelled"])
        self.assertEqual(self.boards[0].acts.state_of(cid_of(1)), "")
        paused = self.post("/api/act", {"action": "pause", "task": TASK, "step": "act"})  # it was never paused: the old call works
        self.assertEqual(paused[0], 200)

    def test_a_cancel_after_it_ran_is_too_late_and_points_to_the_reverse(self) -> None:
        self.hold(seconds=0.2)
        self.outcome(cid_of(1))
        status, data, _ = self.post("/api/cancel", {"cid": cid_of(1)})
        self.assertEqual((status, data["ok"], data["why"], data["state"], data["reverse"], data["via"]), (200, False, "too-late", "done", True, "resume"))
        self.assertEqual(data["text"], messages.text("hold.too_late.reverse"))

    def test_a_cancel_after_a_decision_with_no_reverse_ran_says_it_cannot_be_taken_back(self) -> None:
        with mock.patch.object(boardserve.Board, "act", return_value={"waived": True}):  # a decision with no reverse that is easy to make: Waive checks
            self.post("/api/act", {"action": "review waive", "task": TASK, "step": "act", "cid": cid_of(2), "hold": 0.2})
            self.outcome(cid_of(2))
        status, data, _ = self.post("/api/cancel", {"cid": cid_of(2)})
        self.assertEqual((data["why"], data["reverse"]), ("too-late", False))
        self.assertEqual(data["text"], messages.text("hold.too_late.final"))

    def test_two_tabs_both_hear_the_held_card_and_either_can_cancel_it(self) -> None:
        second = self.other_tab()
        self.assertNotEqual(second, self.tabs[0])
        self.hold(seconds=3)
        self.assertEqual([line["state"] for line in self.lines_of(cid_of(1))], ["held"])  # one numbered event in the hub's stream: every tab's stream carries it
        status, data, _ = self.request("POST", "/api/held", {}, cookie=second)
        self.assertEqual((status, [one["cid"] for one in data["held"]]), (200, [cid_of(1)]))
        self.assertEqual((data["held"][0]["task"], data["held"][0]["act"]), (TASK, "pause"))
        self.assertGreater(data["held"][0]["left"], 1.5)
        cancelled = self.request("POST", "/api/cancel", {"cid": cid_of(1)}, cookie=second)
        self.assertEqual(cancelled[1]["state"], "cancelled")
        self.assertEqual(self.request("POST", "/api/held", {}, cookie=self.tabs[0])[1]["held"], [])
        again = self.post("/api/cancel", {"cid": cid_of(1)})[1]
        self.assertEqual((again["ok"], again["state"], again["again"]), (True, "cancelled", True))

    def test_a_reloaded_page_gets_what_is_held_with_its_due_from_the_board(self) -> None:
        _s, first, _h = self.hold(seconds=5)
        time.sleep(0.3)
        status, data, _ = self.post("/api/held", {})
        self.assertEqual(status, 200)
        self.assertEqual(data["ok"], True)
        self.assertEqual([(one["cid"], one["due"]) for one in data["held"]], [(cid_of(1), first["due"])])
        self.assertLess(data["held"][0]["left"], first["left"])
        self.assertEqual(data["expired"], [])

    def test_a_post_sent_twice_is_held_once(self) -> None:
        self.hold(seconds=2)
        status, again, _ = self.hold(seconds=2)
        self.assertEqual((status, again["accepted"], "due" in again), (200, True, True))
        self.assertEqual([line["state"] for line in self.lines_of(cid_of(1))], ["held"])
        self.post("/api/cancel", {"cid": cid_of(1)})

    def test_a_cancel_that_comes_before_its_post_leaves_the_post_not_run(self) -> None:
        self.assertEqual(self.post("/api/cancel", {"cid": cid_of(1)})[1]["early"], True)
        status, data, _ = self.hold(seconds=0.2)
        self.assertEqual((status, data["accepted"], data["cid"], data["cancelled"]), (200, True, cid_of(1), True))
        time.sleep(0.6)
        self.assertEqual(self.lines_of(cid_of(1)), [])

    def test_extend_moves_the_due_time_in_the_answer_and_in_an_event(self) -> None:
        _s, first, _h = self.hold(seconds=1.0)
        status, data, _ = self.post("/api/extend", {"cid": cid_of(1), "seconds": 3})
        self.assertEqual((status, data["ok"]), (200, True))
        self.assertGreater(data["due"], first["due"])
        self.assertEqual([line["state"] for line in self.lines_of(cid_of(1))], ["held", "held"])
        time.sleep(1.4)
        self.assertEqual(self.boards[0].acts.state_of(cid_of(1)), "")  # past the first due, not run
        self.assertEqual(self.post("/api/cancel", {"cid": cid_of(1)})[1]["ok"], True)
        self.assertEqual(self.post("/api/extend", {"cid": cid_of(1), "seconds": 3})[1]["why"], "too-late")

    def test_two_decisions_on_one_task_queue_and_the_cancel_of_the_first_takes_the_second(self) -> None:
        self.hold(cid_of(1), seconds=3)
        status, data, _ = self.post("/api/close", {"task": TASK, "step": "act", "cid": cid_of(2), "hold": 3})
        self.assertEqual(data["behind"], cid_of(1))
        found = self.post("/api/cancel", {"cid": cid_of(1)})[1]
        self.assertEqual(found["queued"], [cid_of(2)])
        self.assertEqual(found["text"], messages.text("hold.cancelled.queue", n=1))
        self.assertEqual([line["state"] for line in self.lines_of(cid_of(2))], ["held", "cancelled"])
        self.assertEqual(self.lines_of(cid_of(2))[1]["queue_of"], cid_of(1))

    def test_no_hold_asked_or_the_policy_zero_is_todays_behaviour(self) -> None:
        status, data, _ = self.post("/api/act", {"action": "pause", "task": TASK, "step": "act", "cid": cid_of(1)})
        self.assertEqual((status, data["accepted"], "due" in data), (200, True, False))
        self.assertEqual(self.outcome(cid_of(1))["state"], "done")
        self.assertEqual([line["state"] for line in self.lines_of(cid_of(1))], ["accepted", "done"])
        path = config.override_path(self.root, "task")
        data_now = json.loads(path.read_text(encoding="utf-8"))
        data_now["board"]["decision_hold_seconds"] = 0
        path.write_text(json.dumps(data_now), encoding="utf-8")
        status, data, _ = self.hold(cid_of(2), seconds=True, action="resume")
        self.assertEqual((status, data["accepted"], "due" in data), (200, True, False))
        self.assertEqual([line["state"] for line in self.lines_of(cid_of(2))][:1], ["accepted"])
        self.assertEqual(self.post("/api/held", {})[1]["held"], [])

    def test_a_call_that_is_not_a_decision_is_not_held_even_when_the_page_asks(self) -> None:
        status, data, _ = self.post("/api/draft", {"task": TASK, "op": "add", "text": "a note", "cid": cid_of(3), "hold": True})
        self.assertEqual((status, data["accepted"], "due" in data), (200, True, False))
        self.assertEqual(self.outcome(cid_of(3))["state"], "done")

    def test_the_new_paths_need_a_paired_browser(self) -> None:
        for path in ("/api/cancel", "/api/extend", "/api/held"):
            self.assertEqual(self.request("POST", path, {"cid": cid_of(1)})[0], 403, path)

    def test_the_super_agents_own_press_is_never_held_by_this_path(self) -> None:
        answer = self.boards[0].press(self.tabs[0].split("=", 1)[1], "/api/act", {"action": "pause", "task": TASK, "step": "act", "hold": True}, cid_of(4), wait=10.0)
        self.assertEqual(answer["status"], "done")

    def test_a_decision_that_fails_at_due_is_told_failed_by_the_acts_event_as_always(self) -> None:
        self.post("/api/act", {"action": "dismiss action", "task": TASK, "code": "ZZZZZZ", "step": "act", "cid": cid_of(1), "hold": 0.2})
        line = self.outcome(cid_of(1))
        self.assertEqual(line["state"], "failed")
        self.assertTrue(line["why"])

    def test_the_new_paths_are_known_posts_and_read_only(self) -> None:
        for path in ("/api/cancel", "/api/extend", "/api/held"):
            self.assertIn(path, boardserve.KNOWN_POST)
            self.assertIn(path, boardserve.READ_ONLY)


class TodayTests(HeldPause, Ended):
    """F10: Today offers the Undo of what the person pressed."""

    def test_the_persons_held_press_is_a_row_with_a_cancel_then_a_done_row_with_an_undo_then_an_undone_one_with_a_redo(self) -> None:
        self.post("/api/act", {"action": "pause", "task": TASK, "step": "act", "cid": cid_of(1), "hold": 1.0})
        today = superday.day(self.root)
        row = [one for one in today["rows"] if one.get("cid") == cid_of(1)][0]
        self.assertEqual((row["by"], row["act"], row["result"], row["undo"]["can"]), ("you", "pause", "held", "cancel"))
        self.outcome(cid_of(1))
        row = [one for one in superday.day(self.root)["rows"] if one.get("cid") == cid_of(1)][0]
        self.assertEqual((row["by"], row["result"], row["undo"]["can"], row["undo"]["via"]), ("you", "done", "undo", "resume"))
        self.assertEqual(superday.day(self.root)["counts"]["you"], 1)
        self.assertEqual([one for one in superday.day(self.root)["rows"] if one["act"] == "pause"].__len__(), 1)  # the journal has it once: the board's own `pressed` line is for presses with no `did` chain
        # the page's Undo of it: the endpoint of the Super agent's undo presses the reverse as the person's own
        status, data, _ = self.post("/api/super/undo", {"cid": cid_of(1), "op": "undo"})
        self.assertEqual((status, data["ok"], data["state"]), (200, True, "undone"))
        row = [one for one in superday.day(self.root)["rows"] if one.get("cid") == cid_of(1)][0]
        self.assertEqual((row["result"], row["undo"]["can"]), ("undone", "redo"))

    def test_a_cancelled_press_is_an_undone_row_and_a_press_with_no_reverse_has_no_undo(self) -> None:
        self.post("/api/act", {"action": "pause", "task": TASK, "step": "act", "cid": cid_of(1), "hold": 5})
        self.post("/api/cancel", {"cid": cid_of(1)})
        row = [one for one in superday.day(self.root)["rows"] if one.get("cid") == cid_of(1)][0]
        self.assertEqual((row["result"], row["undo"]["can"]), ("undone", "redo"))
        with mock.patch.object(boardserve.Board, "act", return_value={"waived": True}):
            self.post("/api/act", {"action": "review waive", "task": TASK, "step": "act", "cid": cid_of(2), "hold": 0.2})
            self.outcome(cid_of(2))
        stop = [one for one in superday.day(self.root)["rows"] if one.get("cid") == cid_of(2)][0]
        self.assertEqual((stop["by"], stop["result"]), ("you", "done"))
        self.assertNotIn("undo", stop)

    def test_a_press_with_only_a_pressed_line_has_no_undo_and_no_error(self) -> None:
        superjournal.append(self.root, "pressed", by="you", task="T", act="pause", result="done")  # a line with no cid, as old journals have
        superjournal.append(self.root, "pressed", by="you", task="T", act="pause", result="done", cid=cid_of(8))
        rows = superday.day(self.root)["rows"]
        self.assertTrue(all("undo" not in row for row in rows if row["act"] == "pause"))


class SuperUndoOfPersonTests(HoldCase):
    def test_the_reverse_of_the_persons_done_press_is_pressed_as_the_persons_own(self) -> None:
        self.hold(1)
        self.after(10)
        self.runner.release(self.clock)
        found = self.runner.undo(TOKEN, cid_of(1), "undo")
        self.assertEqual(found, {"ok": True, "state": "undone"})
        self.assertEqual([(call["body"]["action"], call["by"]) for call in self.board.calls], [("pause", "page"), ("resume", "page")])
        today = superday.day(self.root, now=self.clock)
        self.assertEqual([row for row in today["rows"] if row.get("cid") == cid_of(1)][0]["result"], "undone")


if __name__ == "__main__":
    unittest.main()
