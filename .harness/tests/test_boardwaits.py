"""1.8.5: the board between "sent" and "the agent works" (starting), a chat whose last turn failed (error), chats the board made whose task is not there yet (making), and a task's display name."""

from __future__ import annotations

import os
import threading
import time
import unittest
from unittest import mock
from types import SimpleNamespace
from typing import Any, Dict, Tuple

import support  # noqa: F401 - HARNESS_VSCODE_CLI=off
from test_chatnew import GOOD, CreateCase
from test_chatsend import SendCase
from test_vslink import until

from core import ahp, messages, tasks
from modules.task import boardserve, chatlive, superbrain, superview, task as task_ops, tasklife, vslink
from taskcase import NAME, TASK, TaskCase


class FakeLink:
    """What `settle` asks of the link: the chat of a task and where its turns stand."""

    def __init__(self) -> None:
        self.chat: Dict[str, Any] = {"bound": True, "state": "idle"}
        self.mark: Tuple[str, str, str] = ("c1", "t1", "")

    def chat_of(self, _task: str, _name: str = "") -> Dict[str, Any]:
        return dict(self.chat)

    def turn_mark(self, _task: str) -> Tuple[str, str, str]:
        return self.mark

    def made_stage(self, _name: str) -> str:
        return getattr(self, "making", "")


def board() -> Any:
    return SimpleNamespace(started={}, started_lock=threading.Lock(), link=FakeLink(), session_of=lambda found: str(found.get("session_id") or ""))


def row(link: FakeLink, **extra: Any) -> Dict[str, Any]:
    base = {"task": "t/a", "status": "open", "paused_since": "", "state": "waiting", "active": False, "held": True, "waiting": "Approve the plan", "waiting_why": "go-plan",
            "waiting_tip": "", "waiting_since": "2026-11-18T00:00:00+00:00", "waiting_from": "x", "chat": dict(link.chat)}
    base.update(extra)
    return base


def settle(fake: Any, found: Dict[str, Any]) -> bool:
    found["chat"] = dict(fake.link.chat)
    return boardserve.Board.settle(fake, found)


def begin(fake: Any, what: str = "go") -> None:
    boardserve.Board.begin(fake, "t/a", what, boardserve.Board.before(fake, "t/a"))


class StartingTests(unittest.TestCase):
    def test_after_a_send_the_row_is_starting_and_waits_for_nothing_until_the_chat_works(self) -> None:
        fake = board()
        begin(fake)
        found = row(fake.link)
        self.assertTrue(settle(fake, found))
        self.assertEqual((found["state"], found["starting"]["what"], found["starting"]["late"]), ("working", "go", False))
        self.assertEqual([found[key] for key in boardserve.WAIT_FIELDS], [""] * len(boardserve.WAIT_FIELDS))
        fake.link.chat["state"] = "busy"
        found = row(fake.link, state="working", waiting="", waiting_why="")
        settle(fake, found)
        self.assertNotIn("starting", found)
        self.assertEqual(fake.started, {})

    def test_a_turn_that_ran_and_ended_before_the_board_looked_ends_it_too(self) -> None:
        fake = board()
        begin(fake)
        fake.link.mark = ("c1", "t1", "t2")  # the chat has the new turn; the list of sessions still says idle: still starting
        found = row(fake.link)
        settle(fake, found)
        self.assertEqual(found["state"], "working")
        fake.link.mark = ("c1", "t2", "")  # a new last turn; the chat is idle again
        found = row(fake.link, waiting="", waiting_why="", state="quiet")
        settle(fake, found)
        self.assertNotIn("starting", found)
        self.assertEqual(found["state"], "quiet")

    def test_a_running_turn_answers_the_marks_the_hooks_have_not_taken_away_yet(self) -> None:
        fake = board()
        fake.link.chat = {"bound": True, "state": "busy"}
        for why in boardserve.ANSWERED_BY_A_TURN:
            found = row(fake.link, waiting_why=why)
            settle(fake, found)
            self.assertEqual((found["state"], found["waiting_why"], found["waiting"]), ("working", "", ""), why)
        found = row(fake.link, waiting_why="outbox")  # a held call still waits for the person while the agent works on
        settle(fake, found)
        self.assertEqual(found["waiting_why"], "outbox")

    def test_a_busy_chat_with_a_fresh_turn_is_working_while_the_hooks_have_not_written(self) -> None:
        """F14: after a send the chat runs a turn, the hook log has not written yet: the row is not "quiet"."""
        fake = board()
        fresh = boardserve.ahp.utc_stamp()
        old = (boardserve.datetime.datetime.now(boardserve.datetime.timezone.utc) - boardserve.datetime.timedelta(minutes=10)).isoformat()
        fake.link.chat = {"bound": True, "state": "busy", "started_at": fresh}
        found = row(fake.link, state="quiet", active=False, waiting="", waiting_why="")
        settle(fake, found)
        self.assertEqual(found["state"], "working")
        fake.link.chat = {"bound": True, "state": "busy", "started_at": old}  # a turn that began long ago and left no trace stays quiet
        found = row(fake.link, state="quiet", active=False, waiting="", waiting_why="")
        settle(fake, found)
        self.assertEqual(found["state"], "quiet")
        for chat in ({"bound": True, "state": "busy"}, {"bound": True, "state": "busy", "started_at": "nonsense"}, {"bound": True, "state": "idle", "started_at": fresh}):
            fake.link.chat = chat  # no stamp, a bad stamp, no running turn: as before
            found = row(fake.link, state="quiet", active=False, waiting="", waiting_why="")
            settle(fake, found)
            self.assertEqual(found["state"], "quiet", chat)
        fake.link.chat = {"bound": True, "state": "busy", "started_at": fresh}
        found = row(fake.link, state="paused", paused_since="2026-11-18T00:00:00+00:00", waiting="", waiting_why="")
        settle(fake, found)
        self.assertEqual(found["state"], "paused")

    def test_a_decision_waits_for_the_turn_to_end(self) -> None:
        """1.8.49: while the agent works, a requirement, a plan or a delivery waits for nobody yet; what holds the agent still does. A chat that runs no turn is not at work."""
        fake = board()
        fake.link.chat = {"bound": True, "state": "busy"}
        for why in ("req", "plan", "promote", "review"):  # 1.9.2: `accept` is answered by a running turn (below), unless the mark is the turn's own
            found = row(fake.link, state="working", active=True, waiting_why=why, actions=[{"action": "confirm-req"}, {"action": "approve-plan"}, {"action": "steer"}])
            settle(fake, found)
            self.assertEqual((why, found["state"], found["waiting_why"], found["waiting"], found["waited_s"], found["after_turn"]), (why, "working", "", "", None, why))
            self.assertEqual([item["action"] for item in found["actions"]], ["steer"])
            self.assertEqual(superview.build({"rows": [found]})["status"]["waiting"], 0)
        for why in ("outbox", "confirm", "question"):
            found = row(fake.link, state="working", active=True, waiting_why=why)
            settle(fake, found)
            self.assertEqual((why, found["waiting_why"]), (why, why))
        fake.link.chat = {"bound": True, "state": "idle"}  # the hook log still says at work; the chat runs no turn: the wait shows
        found = row(fake.link, state="working", active=True, waiting_why="plan", actions=[{"action": "approve-plan"}])
        settle(fake, found)
        self.assertNotEqual(found["state"], "working")
        self.assertEqual((found["waiting_why"], [item["action"] for item in found["actions"]]), ("plan", ["approve-plan"]))
        self.assertEqual(superview.build({"rows": [found]})["status"]["waiting"], 1)

    def test_an_unknown_chat_state_does_not_end_it(self) -> None:
        fake = board()
        begin(fake, "newchat")
        fake.link.chat = {"bound": True, "state": "unknown"}
        fake.link.mark = ("c2", "", "")  # the new chat is bound; the host lists it only once its first turn runs
        found = row(fake.link)
        settle(fake, found)
        self.assertEqual(found["starting"]["what"], "newchat")
        fake.link.chat = {"bound": True, "state": "busy"}
        found = row(fake.link)
        settle(fake, found)
        self.assertEqual(found["starting"]["stage"], "opening")  # 1.9.13: the first turn runs; the agent has not opened the task yet (its session is the one before)
        found = row(fake.link, session_id="sess-new")  # the agent ran `task open`
        settle(fake, found)
        self.assertNotIn("starting", found)

    def test_after_two_minutes_it_is_late_and_the_row_is_as_it_is(self) -> None:
        fake = board()
        begin(fake)
        fake.started["t/a"]["mono"] -= boardserve.START_LATE + 1
        found = row(fake.link)
        settle(fake, found)
        self.assertTrue(found["starting"]["late"])
        self.assertEqual((found["state"], found["waiting_why"]), ("waiting", "go-plan"))
        fake.started["t/a"]["mono"] -= boardserve.START_FORGET
        found = row(fake.link)
        settle(fake, found)
        self.assertNotIn("starting", found)
        self.assertEqual(fake.started, {})

    def test_a_new_chat_vs_code_is_still_making_is_never_late(self) -> None:
        """1.8.7: Go on in a new chat on a slow computer: VS Code may take minutes to make the chat; the row keeps saying starting, not "no start seen"."""
        fake = board()
        begin(fake, "newchat")
        fake.started["t/a"]["mono"] -= boardserve.START_LATE + 1
        fake.link.making = "asking"
        found = row(fake.link, name="a")
        settle(fake, found)
        self.assertFalse(found["starting"]["late"])
        fake.link.making = ""
        found = row(fake.link, name="a")
        settle(fake, found)
        self.assertTrue(found["starting"]["late"])

    def test_a_closed_or_paused_task_lets_go(self) -> None:
        for extra in ({"status": "closed"}, {"paused_since": "2026-11-18T00:00:00+00:00"}):
            fake = board()
            begin(fake)
            found = row(fake.link, **extra)
            settle(fake, found)
            self.assertNotIn("starting", found, extra)
            self.assertEqual(fake.started, {}, extra)

    def test_a_reopen_holds_on_the_closed_row_with_its_stage_and_is_never_late_while_the_chat_is_made_or_opens_it(self) -> None:  # 1.8.50
        fake = board()
        fake.link.chat = {"bound": False}
        fake.link.mark = ("", "", "")
        begin(fake, "reopen")
        fake.started["t/a"]["mono"] -= boardserve.START_LATE + 1
        for stage in ("asking", "sent", "opening"):
            fake.link.making = stage
            found = row(fake.link, name="a", status="closed", state="closed", actions=[{"action": "archive", "command": ""}, {"action": "reopen", "command": ""}])
            self.assertFalse(settle(fake, found))
            self.assertEqual([item["action"] for item in found["actions"]], ["reopen"])  # no Archive while the agent is about to open it
            self.assertEqual((found["starting"]["what"], found["starting"]["late"], found["starting"]["stage"]), ("reopen", False, stage))
            self.assertEqual(found["state"], "closed")  # the row stays a closed one
        fake.link.making = ""  # the agent opened it: the new chat is bound and works
        fake.link.chat = {"bound": True, "state": "busy"}
        found = row(fake.link, name="a", state="working", waiting="", waiting_why="")
        settle(fake, found)
        self.assertNotIn("starting", found)
        self.assertEqual(fake.started, {})

    def test_a_refused_new_chat_is_late_at_once(self) -> None:
        fake = board()
        begin(fake, "reopen")
        fake.link.making = "refused"
        found = row(fake.link, name="a", status="closed")
        settle(fake, found)
        self.assertTrue(found["starting"]["late"])

    def test_checks_after_the_close_end_when_the_first_turn_runs(self) -> None:
        fake = board()
        fake.link.chat = {"bound": False}
        begin(fake, "after")
        fake.link.making = "sent"
        found = row(fake.link, name="a", status="closed")
        settle(fake, found)
        self.assertEqual(found["starting"]["what"], "after")
        fake.link.making = "opening"
        found = row(fake.link, name="a", status="closed")
        settle(fake, found)
        self.assertNotIn("starting", found)

    def test_a_plain_mark_on_a_closed_task_still_lets_go(self) -> None:
        fake = board()
        begin(fake, "newchat")
        fake.link.making = "asking"
        found = row(fake.link, name="a", status="closed")
        settle(fake, found)
        self.assertNotIn("starting", found)

    def test_try_again_on_a_failed_chat_is_starting_until_the_chat_leaves_the_error(self) -> None:
        fake = board()
        fake.link.chat = {"bound": True, "state": "error", "error": {"message": "rate limit", "resumable": True}}
        begin(fake, "retry")
        found = row(fake.link)
        settle(fake, found)
        self.assertEqual((found["state"], found["starting"]["what"]), ("working", "retry"))
        self.assertNotIn("error", found)
        fake.link.chat = {"bound": True, "state": "busy"}
        found = row(fake.link)
        settle(fake, found)
        self.assertNotIn("starting", found)

    def test_a_chat_that_fails_after_the_send_ends_it_with_the_error(self) -> None:
        fake = board()
        begin(fake)
        fake.link.chat = {"bound": True, "state": "error", "error": {"message": "rate limit", "resumable": True}}
        found = row(fake.link)
        settle(fake, found)
        self.assertNotIn("starting", found)
        self.assertEqual((found["state"], found["error"]["message"]), ("error", "rate limit"))


class OneStateTests(TaskCase):
    """1.9.2 (U8): the rows, Super's view, the digest of the Super agent, the task page and the Live topic say the same state for the same task, from one decision per row build."""

    def setUp(self) -> None:
        super().setUp()
        self.new()
        self.board = boardserve.Board(self.root, False, 0, ["steer", "stop", "send"])
        self.chat: Dict[str, Any] = {"bound": True, "state": "idle"}
        patch = mock.patch.object(self.board.link, "chat_of", side_effect=lambda _task, _name="": dict(self.chat))
        patch.start()
        self.addCleanup(patch.stop)

    def agent_at_work(self) -> None:
        with task_ops.locked(self.root, TASK) as data:
            data["waiting"] = None

    def mark(self, why: str, since: str) -> None:
        with task_ops.locked(self.root, TASK) as data:
            data["waiting"] = {"why": why, "since": since}

    def every_place(self) -> Dict[str, Any]:
        """The state of the task in each place on the server that draws it."""
        result = self.board.rows()
        row = next(item for item in result["rows"] if item["name"] == NAME)
        view = superview.build(result)
        mate = next(item for item in view["mates"] if item["task"] == NAME)
        text = superbrain.digest(view, rows=result["rows"])
        page = self.board._desk(NAME)
        return {"row": (row["state"], row["state_why"], row["state_v"], row["working_since"]), "mate": (mate["row_state"], mate["state_why"], mate["state_v"], mate["working_since"]), "page": (page["state"], page["state_why"], page["state_v"], page["working_since"]),
                "digest": next(line for line in text.splitlines() if line.startswith(f"- {NAME}")), "view": view, "text": text}

    def agree(self) -> Dict[str, Any]:
        found = self.every_place()
        self.assertEqual(found["row"], found["mate"], found)
        self.assertEqual(found["row"], found["page"], found)
        return found

    def test_a_delivered_task_with_a_busy_chat_is_working_in_every_place(self) -> None:
        """Mismatch 2: the accept mark of the turn before must not beat a busy chat."""
        self.mark("accept", "2020-01-01T00:00:00+00:00")
        self.chat = {"bound": True, "state": "busy", "started_at": utc_stamp_ago(30)}
        found = self.agree()
        self.assertEqual(found["row"][:2], ("working", "turn"))
        self.assertEqual(found["row"][3], self.chat["started_at"])
        self.assertIn("working", found["digest"])
        self.assertEqual(found["view"]["items"], [])

    def test_the_stop_mark_and_an_idle_chat_wait_for_the_person_in_every_place(self) -> None:
        self.mark("stopped", utc_stamp_ago(1))
        found = self.agree()
        self.assertEqual(found["row"][:2], ("waiting", "stopped"))
        self.assertEqual([(item["task"], item["why"]) for item in found["view"]["items"]], [(NAME, "stopped")])
        self.assertIn("needs the person", found["digest"])

    def test_a_question_before_the_status_flips_is_a_wait_in_every_place(self) -> None:
        """Mismatch 3: the host lists a question while the session still says busy."""
        self.chat = {"bound": True, "state": "busy", "started_at": utc_stamp_ago(30)}
        ask = {"kind": "question", "supported": True, "message": "Which one?", "since": utc_stamp_ago(1), "options": [], "id": "i1"}
        with mock.patch.object(self.board.link, "ask_of", return_value=ask):
            found = self.agree()
        self.assertEqual(found["row"][:2], ("waiting", "question"))
        self.assertEqual([item["why"] for item in found["view"]["items"]], ["question"])

    def test_a_stuck_turn_is_stuck_in_the_view_and_the_digest_alike(self) -> None:
        """Mismatch 8: the digest has the stuck fact the cards have, without `row["super"]`."""
        from core.logs import session_log_path

        data = tasks.read(self.root, TASK)
        path = session_log_path(self.root, str(data.get("surface") or "vscode"), str(data.get("session_id") or ""))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
        old = time.time() - 5000
        os.utime(path, (old, old))
        self.agent_at_work()
        self.chat = {"bound": True, "state": "busy", "started_at": utc_stamp_ago(5)}
        self.assertEqual(self.agree()["row"][:2], ("working", "turn"))  # S1: the turn began 5 s ago, the log is hours old: not stuck
        self.chat = {"bound": True, "state": "busy", "started_at": utc_stamp_ago(700)}
        self.board.shown.forget(set())
        found = self.agree()
        self.assertEqual(found["row"][:2], ("working", "stuck"))
        self.assertEqual((found["view"]["status"]["stuck"], found["view"]["mates"][0]["state"], found["view"]["items"][0]["why"]), (1, "stuck", "stuck"))
        self.assertIn("stuck", found["digest"])
        self.assertIn("1 stuck", found["text"].splitlines()[0])

    def test_a_paused_task_is_paused_not_idle_and_counts_agree_with_the_lists_filter(self) -> None:
        with task_ops.locked(self.root, TASK) as data:
            data["paused"] = {"since": "2026-12-02T10:00:00+00:00", "by": "person"}
            data["events"] = (data.get("events") or []) + [{"what": "pause", "at": "2026-12-02T10:00:00+00:00"}]
        found = self.agree()
        self.assertEqual(found["row"][:2], ("paused", "paused"))
        status = found["view"]["status"]
        self.assertEqual((status["paused"], status["resting"], status["idle"], found["view"]["items"]), (1, 1, 1, []))

    def test_the_end_of_a_turn_is_not_shown_until_both_agree_or_two_seconds_passed(self) -> None:
        self.chat = {"bound": True, "state": "busy", "started_at": utc_stamp_ago(30)}
        self.agent_at_work()
        self.assertEqual(self.agree()["row"][:2], ("working", "turn"))
        clock = [time.monotonic()]
        self.board.shown.clock = lambda: clock[0]
        self.chat = {"bound": True, "state": "idle"}  # the host says the turn ended; the Stop hook has not written its mark yet
        self.assertEqual(self.agree()["row"][:2], ("working", "turn"))
        clock[0] += 1.0
        self.assertEqual(self.agree()["row"][:2], ("working", "turn"))
        self.mark("stopped", utc_stamp_ago(0))  # the mark arrives: both agree at once
        self.assertEqual(self.agree()["row"][:2], ("waiting", "stopped"))

    def test_the_end_held_by_one_source_is_let_go_after_two_seconds_and_built_again_then(self) -> None:
        self.chat = {"bound": True, "state": "busy", "started_at": utc_stamp_ago(30)}
        self.agent_at_work()
        self.agree()
        clock = [time.monotonic()]
        self.board.shown.clock = lambda: clock[0]
        self.chat = {"bound": True, "state": "idle"}
        row = next(item for item in self.board.rows()["rows"] if item["name"] == NAME)
        self.assertEqual(row["state"], "working")
        due = self.board._clock_due(row)
        self.assertIsNotNone(due)
        self.assertLess(due - time.time(), tasklife.HOLD_SECONDS + 0.5)  # the hub builds the row again then
        clock[0] += 2.5
        self.assertEqual(next(item for item in self.board.rows()["rows"] if item["name"] == NAME)["state"], "quiet")

    def test_the_live_topic_carries_the_rows_state_and_asks_again_when_only_it_changed(self) -> None:
        board = self.board
        rows = {NAME: {"task": TASK, "name": NAME, "state": "working", "state_why": "turn", "state_v": 7, "working_since": "2026-12-02T10:05:00+00:00"}}
        calls = []

        def live(task: str, last: str = "", have: int = -1) -> Dict[str, Any]:
            calls.append((task, last, have))
            return {"rev": "c1:3:busy"} if last != "c1:3:busy" else {"rev": last, "same": True}

        with mock.patch.object(board, "peek_row", side_effect=lambda name: rows.get(name)), mock.patch.object(board.link, "live", side_effect=live):
            first = board.live_answer(TASK, "", -1)
            self.assertEqual((first["rev"], first["row"]), ("c1:3:busy|7", {"state": "working", "why": "turn", "v": 7, "since": "2026-12-02T10:05:00+00:00"}))
            self.assertEqual(board.live_answer(TASK, first["rev"], 5), {"rev": first["rev"], "same": True})  # nothing changed
            rows[NAME] = dict(rows[NAME], state="waiting", state_why="stopped", state_v=8, working_since="")  # the row changed, the chat did not
            again = board.live_answer(TASK, first["rev"], 5)
            self.assertEqual((again["rev"], again["row"]["state"], again["row"]["v"], again.get("same")), ("c1:3:busy|8", "waiting", 8, None))
            self.assertEqual(calls[-1], (TASK, "c1:3:busy~", 5))  # the chat was asked again with a rev that never matches, and `have` kept: the page gets its items as stubs and the state
            self.assertEqual(board.live_answer(TASK, "c1:3:busy", 5), {"rev": "c1:3:busy", "same": True})  # a page that has no suffix yet is asked plainly: nothing changed in the chat, nothing sent
            self.assertEqual(calls[-1][1], "c1:3:busy")
            self.assertEqual(board.live_answer(TASK, "c1:3:old", 5)["rev"], "c1:3:busy|8")  # a changed chat: the answer, with the suffix and the row
        with mock.patch.object(board, "peek_row", return_value=None), mock.patch.object(board.link, "live", side_effect=live):
            self.assertEqual(board.live_answer(TASK, "c1:3:busy|7", 1), {"rev": "c1:3:busy", "same": True})  # no row: the plain answer, the suffix taken off


def utc_stamp_ago(seconds: float) -> str:
    return (boardserve.datetime.datetime.now(boardserve.datetime.timezone.utc) - boardserve.datetime.timedelta(seconds=seconds)).isoformat()


class FreshMarkTests(unittest.TestCase):
    """1.9.2 (U8): a Stop mark the running turn left itself is not answered by it; one of the turn before is."""

    def test_a_mark_older_than_the_turn_is_answered_and_a_newer_one_is_left_for_the_hold(self) -> None:
        fake = board()
        started = "2026-12-02T10:05:00+00:00"
        fake.link.chat = {"bound": True, "state": "busy", "started_at": started}
        for why in ("stopped", "accept", "autorun", "cancelled"):
            old = row(fake.link, waiting_why=why, waiting_since="2026-12-02T10:00:00+00:00")
            settle(fake, old)
            self.assertEqual((why, old["state"], old["waiting_why"]), (why, "working", ""))
            own = row(fake.link, waiting_why=why, waiting_since="2026-12-02T10:05:20+00:00")
            settle(fake, own)
            self.assertEqual((why, own["state"], own["waiting_why"]), (why, "waiting", why))


class WakeTests(unittest.TestCase):
    """Review 1: an approval's go-on is sent in the background; the row must say starting from the answer to the approval, not from when VS Code took the message."""

    def fake(self, outcome: str, gate: threading.Event) -> Any:
        fake = board()

        def wake_go(_task: str, _words: str = "") -> str:
            gate.wait(5)
            return outcome

        fake.wake_go = wake_go
        fake.before = lambda task: boardserve.Board.before(fake, task)
        fake.begin = lambda task, what, pre: boardserve.Board.begin(fake, task, what, pre)
        return fake

    def test_the_row_is_starting_while_the_go_on_is_still_on_its_way(self) -> None:
        gate = threading.Event()
        fake = self.fake("message", gate)
        boardserve.Board.wake_soon(fake, "t/a")
        found = row(fake.link)
        settle(fake, found)
        self.assertEqual((found["state"], found["starting"]["what"]), ("working", "go"))
        gate.set()
        fake.woken.join(5)
        self.assertIn("t/a", fake.started)  # it went: starting until the chat works

    def test_a_go_on_that_does_not_go_takes_the_mark_away(self) -> None:
        gate = threading.Event()
        gate.set()
        fake = self.fake("", gate)
        boardserve.Board.wake_soon(fake, "t/a")
        fake.woken.join(5)
        self.assertEqual(fake.started, {})
        found = row(fake.link)
        settle(fake, found)
        self.assertNotIn("starting", found)
        self.assertEqual(found["waiting_why"], "go-plan")  # the card that asks to tell the agent comes back

    def test_an_ask_the_host_still_lists_is_not_read_while_starting(self) -> None:
        self.assertTrue(boardserve.starting_now({"starting": {"late": False}}))
        self.assertFalse(boardserve.starting_now({"starting": {"late": True}}))
        self.assertFalse(boardserve.starting_now({}))


class ErrorTests(unittest.TestCase):
    def test_a_failed_chat_makes_the_row_an_error_and_keeps_what_it_waits_for(self) -> None:
        fake = board()
        fake.link.chat = {"bound": True, "state": "error", "error": {"message": "the model call failed", "resumable": False}}
        for state, why in (("working", ""), ("waiting", "req"), ("quiet", "")):
            found = row(fake.link, state=state, waiting_why=why, active=state == "working")
            settle(fake, found)
            self.assertEqual((found["state"], found["active"], found["waiting_why"]), ("error", False, why))
            self.assertEqual(found["error"], {"message": "the model call failed", "resumable": False})

    def test_a_paused_task_or_a_closed_one_is_not_an_error(self) -> None:
        fake = board()
        fake.link.chat = {"bound": True, "state": "error", "error": {}}
        for extra, state in (({"paused_since": "x", "state": "paused"}, "paused"), ({"status": "closed", "state": "closed"}, "closed")):
            found = row(fake.link, **extra)
            settle(fake, found)
            self.assertEqual(found["state"], state)

    def test_error_sorts_first_in_the_list(self) -> None:
        from modules.task import tasklife

        rows = [{"state": "waiting", "waited_s": 50}, {"state": "error", "waited_s": None}]
        tasklife.sort_rows(rows)
        self.assertEqual(rows[0]["state"], "error")


class ChatStateTests(unittest.TestCase):
    FAILED = {"turns": [{"id": "t1", "state": "error", "responseParts": [{"kind": "error", "message": "rate limit", "resumable": True}]}], "activeTurn": None}

    def test_a_failed_last_turn_is_an_error_whatever_the_list_of_sessions_still_says(self) -> None:
        for bits in (ahp.IDLE, ahp.IN_PROGRESS, None):
            self.assertEqual(vslink.chat_state({"status": bits}, {"state": self.FAILED}), "error", bits)
        self.assertEqual(vslink.chat_state({"status": ahp.INPUT_NEEDED}, {"state": self.FAILED}), "input")
        self.assertEqual(vslink.chat_state({"status": ahp.IDLE}, {}), "idle")
        running = dict(self.FAILED, activeTurn={"id": "t2", "responseParts": []})
        self.assertEqual(vslink.chat_state({"status": ahp.IN_PROGRESS}, {"state": running}), "busy")

    def test_live_shows_the_error_part_with_its_words(self) -> None:
        found = chatlive.build(self.FAILED, {})
        self.assertEqual([(item["k"], item["text"], item["resumable"]) for item in found["items"]], [("err", "rate limit", True)])
        long = {"turns": [{"id": "t1", "state": "error", "responseParts": [{"kind": "error", "message": "x" * 900}]}]}
        item = chatlive.build(long, {})["items"][0]
        self.assertLessEqual(len(item["text"]), chatlive.ERROR_CAP + 1)
        self.assertFalse(item["resumable"])


class SuperviewTests(unittest.TestCase):
    def test_a_starting_task_is_a_starting_mate_with_its_display_name(self) -> None:
        rows = [{"task": "t/a", "name": "a", "title": "Fix the late orders", "status": "open", "state": "working", "starting": {"what": "go", "since": "x", "late": False}, "actions": []},
                {"task": "t/b", "name": "b", "status": "open", "state": "working", "actions": []}]
        view = superview.build({"rows": rows})
        self.assertEqual([(mate["task"], mate["state"], mate["label"]) for mate in view["mates"]], [("a", "start", "Fix the late orders"), ("b", "work", "")])
        self.assertEqual(view["status"]["working"], 2)
        rows[0]["starting"]["late"] = True
        self.assertEqual(superview.build({"rows": rows})["mates"][0]["state"], "work")

    def test_a_failed_chat_that_still_waits_for_the_person_is_a_red_mate(self) -> None:
        rows = [{"task": "t/a", "name": "a", "status": "open", "state": "error", "waiting_why": "plan", "waiting": "Approve the plan", "actions": []}]
        view = superview.build({"rows": rows})
        self.assertEqual(view["mates"][0]["state"], "error")
        self.assertEqual([item["why"] for item in view["items"]], ["plan"])  # the decision stays in the queue


class HostWordsTests(unittest.TestCase):
    """1.8.6: a host error says what kind it was (a slow VS Code, Copilot not ready, the host's own words); before, only "AhpError" was shown."""

    def test_each_kind_of_host_error_has_its_own_words(self) -> None:
        slow = boardserve.host_words(ahp.AhpError("createSession: no answer in 40 s"))
        self.assertEqual(slow, messages.text("host.slow", seconds="40"))
        for said in ("createSession failed: Provider copilotcli is not ready", "dispatchAction failed: Client is not connected"):
            self.assertEqual(boardserve.host_words(ahp.AhpError(said)), messages.text("host.copilot"))
        own = boardserve.host_words(ahp.AhpError("createSession failed: the folder is not trusted\n  at line 2"))
        self.assertEqual(own, messages.text("host.said", words="createSession failed: the folder is not trusted at line 2"))
        long = ahp.problem_of(ahp.AhpError("x" * 900))[1]
        self.assertEqual(len(long), ahp.WORDS_MAX)

    def test_an_error_that_is_not_the_hosts_shows_only_its_name(self) -> None:
        words = boardserve.host_words(OSError("/Users/someone/private/file"))
        self.assertEqual(words, messages.text("host.other", error="OSError"))
        self.assertNotIn("/Users", boardserve.ahp_scrub(OSError("/Users/someone/private/file")))

    def test_the_page_waits_longer_than_the_host_may_take_to_make_a_chat(self) -> None:
        self.assertGreater(ahp.CREATE_TIMEOUT, ahp.CALL_TIMEOUT)
        self.assertGreaterEqual(vslink.CREATE_WAIT, ahp.CREATE_TIMEOUT + 15)  # room for the calls after createSession


class ServedTests(SendCase):
    """Through the server, with a fake VS Code."""

    def board_row(self) -> Dict[str, Any]:
        return next(item for item in self.request("POST", "/api/board", {})[1]["rows"] if item["task"] == TASK)

    def test_a_send_makes_the_row_starting_until_the_chat_works(self) -> None:
        self.approve_plan()
        status, data, _ = self.post("/api/send", {"kind": "go", "step": "act"})
        self.assertEqual(status, 200, data)
        found = self.board_row()  # the link already holds the new turn: working at once, as starting or as a busy chat; the go-on card is gone either way
        self.assertEqual((found["state"], found["waiting_why"]), ("working", ""))
        self.busy("t5")
        self.assertTrue(until(lambda: "starting" not in self.board_row()))
        self.assertEqual(self.board_row()["state"], "working")

    def test_try_again_makes_the_row_starting(self) -> None:
        failed = {"id": "t9", "message": {"text": "go"}, "state": "error", "responseParts": [{"kind": "error", "message": "rate limited", "resumable": True}]}
        with self.vs.lock:
            self.vs.chats[self.chat]["state"]["turns"] = [failed]
        found = self.board_row()
        self.assertEqual((found["state"], found["error"]["message"]), ("error", "rate limited"))
        self.assertEqual(self.vs.live(TASK)["state"], "error")
        status, data, _ = self.post("/api/resume", {})
        self.assertEqual(status, 200, data)
        found = self.board_row()
        self.assertEqual((found["state"], found["starting"]["what"]), ("working", "retry"))

    def test_making_lists_the_chats_the_board_made_whose_task_is_not_there(self) -> None:
        with self.vs.lock:
            self.vs.created.append({"name": "new-one", "kind": "dev", "made_at": "2026-11-18T10:00:00+00:00", "session": "s", "chat": "c", "clock": time.monotonic()})
        found = self.request("POST", "/api/board", {})[1]["making"]
        self.assertEqual([(item["name"], item["kind"], item["since"]) for item in found], [("new-one", "dev", "2026-11-18T10:00:00+00:00")])
        self.assertEqual(self.request("POST", "/api/super", {})[1]["making"][0]["name"], "new-one")
        with self.vs.lock:
            self.vs.created.append({"name": "job1", "kind": "dev", "made_at": "2026-11-18T10:01:00+00:00", "session": "s2", "chat": "c2", "clock": time.monotonic()})  # Go on in a new chat
        self.assertEqual([item["name"] for item in self.request("POST", "/api/board", {})[1]["making"]], ["new-one"])

    def test_a_display_name_is_set_shown_and_taken_away(self) -> None:
        status, data, _ = self.post("/api/title", {"title": "  Fix the late orders  "})
        self.assertEqual((status, data["result"]["title"]), (200, "Fix the late orders"))
        self.assertEqual(tasks.read(self.root, TASK)["title"], "Fix the late orders")
        self.assertEqual(self.board_row()["title"], "Fix the late orders")
        self.assertIn("title", [event["what"] for event in tasks.read(self.root, TASK)["events"]])
        status, data, _ = self.post("/api/title", {"title": "x" * (boardserve.TITLE_MAX + 1)})
        self.assertEqual((status, data["error"]), (409, messages.text("title.refused.long", limit=boardserve.TITLE_MAX)))
        for bad in ("two\nlines", "tab\there", "bell\x07", "zero\u200bwidth", "bidi\u202eflip"):
            status, data, _ = self.post("/api/title", {"title": bad})
            self.assertEqual((status, data["error"]), (409, messages.text("title.refused.control")), bad)
        self.assertEqual(self.post("/api/title", {"title": ["a"]})[0], 409)
        self.assertEqual(self.post("/api/title", {"title": False})[0], 409)
        self.assertEqual(tasks.read(self.root, TASK)["title"], "Fix the late orders")  # nothing bad was kept
        self.assertEqual(self.post("/api/title", {"title": "x"}, cookie="")[0], 403)
        self.assertEqual(self.request("POST", "/api/title", {"title": "x"}, cookie=self.cookie)[0], 409)  # no task named
        self.assertEqual(self.post("/api/title", {"title": ""})[0], 200)
        self.assertNotIn("title", tasks.read(self.root, TASK))
        self.assertEqual(self.board_row()["title"], "")


class SlowCallTests(unittest.TestCase):
    def test_a_slow_call_gets_one_log_line_with_the_time_of_each_part(self) -> None:
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            boardserve.log_slow("steer.slow", 18.84, {"look": 17.5, "lane": 1.0, "gate": 0.0, "dispatch": 0.3}, kind="steer")
            boardserve.log_slow("steer.slow", 0.5, {"look": 0.4}, kind="steer")  # not slow: nothing
            boardserve.log_slow("task.slow", 3.0, {"desk": 2.5, "bad": "x"}, task="a")
        lines = out.getvalue().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0], messages.text("steer.slow", seconds="18.8", parts="look 17.5, lane 1.0, dispatch 0.3", kind="steer"))
        self.assertIn("desk 2.5", lines[1])
        self.assertNotIn("bad", lines[1])


class MakingTests(CreateCase):
    def test_a_task_the_board_makes_is_being_created_since_its_chat_was_made(self) -> None:
        status, data, _ = self.make()
        self.assertEqual(status, 200, data)
        found = [item for item in self.request("POST", "/api/board", {})[1]["making"] if item["name"] == GOOD["name"]]
        self.assertEqual([item["kind"] for item in found], [GOOD["kind"]])
        self.assertRegex(found[0]["since"], r"^\d{4}-\d\d-\d\dT")


class NoChatStartTests(TaskCase):
    """1.9.13: a new chat the board makes for a task, and a message to a paused task, show their start until the agent has the task (the steps of a reopen: making the chat, message sent,
    getting ready, opening the task), whatever state the task was in. Found in a lab of 14 tasks (.claude/loops/2026-12-07-nochat-start-bar/test/FINDINGS.md)."""

    def setUp(self) -> None:
        super().setUp()
        self.new()
        self.board = boardserve.Board(self.root, False, 0, ["steer", "stop", "send"])
        self.chat: Dict[str, Any] = {"bound": False, "why": "no-chat"}
        self.stage = ""
        for name, fake in (("chat_of", lambda _task, _name="": dict(self.chat)), ("made_stage", lambda _name: self.stage), ("turn_mark", lambda _task: ("", "", ""))):
            patch = mock.patch.object(self.board.link, name, side_effect=fake)
            patch.start()
            self.addCleanup(patch.stop)

    def row(self) -> Dict[str, Any]:
        return next(item for item in self.board.rows()["rows"] if item["name"] == NAME)

    def pause(self) -> None:
        tasklife.pause(self.root, TASK, interactive=True, force=True)

    def test_the_persons_words_end_a_pause_at_once_and_the_start_shows(self) -> None:
        self.chat = {"bound": True, "state": "idle"}
        self.pause()
        self.assertEqual(self.row()["state"], "paused")
        self.board.begin(TASK, "answer", self.board.before(TASK))
        self.assertFalse(tasklife.paused_since(tasks.read(self.root, TASK)))
        found = self.row()
        self.assertEqual((found["state"], found["starting"]["what"], found["state_why"]), ("working", "answer", "starting"))

    def test_an_approval_or_a_host_question_leaves_a_pause_as_it_is(self) -> None:
        self.chat = {"bound": True, "state": "idle"}
        for what in boardserve.NO_RESUME:
            self.pause()
            self.board.begin(TASK, what, self.board.before(TASK))
            self.assertTrue(tasklife.paused_since(tasks.read(self.root, TASK)), what)
            tasklife.resume(self.root, TASK, interactive=True)

    def test_a_new_chat_for_a_paused_task_shows_its_four_steps_until_the_agent_opens_the_task(self) -> None:
        self.pause()
        self.board.begin(TASK, "newchat", self.board.before(TASK))
        for stage in ("asking", "sent", "judge"):
            self.stage = stage
            found = self.row()
            self.assertEqual((found["state"], found["starting"]["stage"], found["starting"]["late"]), ("working", stage, False), stage)
        self.stage = ""  # VS Code made the chat and the board bound it to the task at once (`vslink._adopt`): the first turn runs, the agent has not opened the task yet
        self.chat = {"bound": True, "state": "busy"}
        found = self.row()
        self.assertEqual((found["state"], found["starting"]["what"], found["starting"]["stage"]), ("working", "newchat", "opening"))
        page = self.board._desk(NAME)  # the task page's row has no session: the board reads it from the task
        self.assertEqual((page["starting"]["stage"], page["state"]), ("opening", "working"))
        with task_ops.locked(self.root, TASK) as data:  # the agent ran `task open`: the task's session is the new chat's
            data["session_id"] = "sess-new-chat"
        self.assertNotIn("starting", self.board._desk(NAME))
        found = self.row()
        self.assertNotIn("starting", found)
        self.assertEqual(self.board.started, {})

    def test_a_new_chat_of_an_open_task_keeps_its_steps_when_the_chat_is_bound_and_busy(self) -> None:
        self.board.begin(TASK, "newchat", self.board.before(TASK))
        self.stage = "sent"
        self.chat = {"bound": True, "state": "busy"}  # the chat's state changed from the one before: before 1.9.13 the mark went here, after "Making chat"
        self.assertEqual(self.row()["starting"]["stage"], "sent")

    def test_an_agent_that_never_opens_the_task_is_late_after_two_minutes_and_let_go_later(self) -> None:
        self.board.begin(TASK, "newchat", self.board.before(TASK))
        self.chat = {"bound": True, "state": "busy"}
        self.board.started[TASK]["mono"] -= boardserve.START_LATE + 1
        found = self.row()
        self.assertEqual((found["starting"]["stage"], found["starting"]["late"]), ("opening", True))
        self.board.started[TASK]["mono"] -= boardserve.START_FORGET
        self.assertNotIn("starting", self.row())
        self.assertEqual(self.board.started, {})

    def test_a_chat_in_its_getting_ready_step_is_still_being_made(self) -> None:
        for stage in vslink.MAKING:
            self.stage = stage
            self.assertTrue(self.board.chat_in_making(TASK), stage)
        self.stage = ""
        self.assertFalse(self.board.chat_in_making(TASK))


if __name__ == "__main__":
    unittest.main()
