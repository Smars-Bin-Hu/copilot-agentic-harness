"""1.9.4 (D7): a wrong code is refused when Approve is pressed, before the board holds the press: no hold, nothing used up, the call still waits. A right code goes through the hold as before."""

from __future__ import annotations

import unittest

import support  # noqa: F401 - the engine on sys.path

from core import approvals, outbox, messages
from modules.task.common import CommandError
from taskcase import NAME, TASK
from test_boardacts import ActsCase
from test_c13_f3 import BatchCase
from test_boardserve import ServeCase  # noqa: F401

CID = "c-00000000000000a1"


class CheckBeforeTheHoldTests(BatchCase):
    def board(self):
        found = super().board()
        found.actions = ["accept", "close", "pause", "resume", "approve-action"]
        return found

    def test_a_wrong_code_is_refused_with_the_flag_and_the_call_still_waits(self) -> None:
        self.new(kind="rca")
        code = self.hold('sqlcmd -S s -Q "SELECT 1"')
        self.stop()
        board = self.board()
        for typed in ("", "ZZZZZZ", code + "X"):
            with self.assertRaises(CommandError) as caught:
                board.act("approve-action", NAME, "check", typed)
            self.assertTrue(caught.exception.wrong, typed)
            self.assertEqual(str(caught.exception), messages.text("desk.outbox.wrong_code"))
        self.assertEqual(self.state(code), "pending")

    def test_a_right_code_passes_the_check_and_is_not_used_up(self) -> None:
        self.new(kind="rca")
        code = self.hold('sqlcmd -S s -Q "SELECT 1"')
        self.stop()
        board = self.board()
        self.assertEqual(board.act("approve-action", NAME, "check", code.lower()), {"ok": True})
        self.assertEqual(board.act("approve-action", NAME, "check", code), {"ok": True})
        self.assertEqual(self.state(code), "pending", "the check approves nothing")

    def test_the_same_look_is_taken_for_a_press_the_board_is_about_to_hold_and_for_a_batch(self) -> None:
        self.new(kind="rca")
        a, b = self.hold('sqlcmd -S s -Q "SELECT 1"'), self.hold('sqlcmd -S s -Q "SELECT 2"')
        self.stop()
        board = self.board()
        with self.assertRaises(CommandError) as one:
            board.check_before_hold("/api/act", {"action": "approve-action", "task": NAME, "step": "act", "code": "ZZZZZZ"})
        self.assertTrue(one.exception.wrong)
        board.check_before_hold("/api/act", {"action": "approve-action", "task": NAME, "step": "act", "code": a})
        with self.assertRaises(CommandError) as many:
            board.batch({"step": "check", "codes": [a, b], "code": "ZZZZZZ"})
        self.assertTrue(many.exception.wrong)
        shown = board.batch({"step": "preview", "codes": [a, b]})["code"]
        self.assertEqual(board.batch({"step": "check", "codes": [a, b], "code": shown}), {"ok": True})
        self.assertEqual([self.state(a), self.state(b)], ["pending", "pending"])
        with self.assertRaises(CommandError) as hold:
            board.check_before_hold("/api/batch", {"step": "act", "codes": [a, b], "code": "ZZZZZZ"})
        self.assertTrue(hold.exception.wrong)

    def test_a_code_of_another_tasks_call_is_wrong_on_this_tasks_card_and_the_terminal_still_takes_it(self) -> None:  # W2-01
        import io

        from core import tasks as task_files

        self.new(kind="rca")
        other = self.hold('sqlcmd -S s -Q "UPDATE t SET a = 1"', task=f"{task_files.TASKS_DIR}/job2", session="sess-other")
        self.stop()
        board = self.board()
        board.actions = board.actions + ["dismiss action"]
        for step in ("check", "act"):
            with self.assertRaises(CommandError) as caught:
                board.act("approve-action", NAME, step, other)
            self.assertTrue(caught.exception.wrong, step)
            self.assertEqual(str(caught.exception), messages.text("desk.outbox.wrong_code"))
        with self.assertRaises(CommandError):
            board.check_before_hold("/api/act", {"action": "approve-action", "task": NAME, "step": "act", "code": other})
        with self.assertRaises(CommandError):
            board.act("dismiss action", NAME, "act", other)
        self.assertEqual(self.state(other), "pending", "nothing approved or dismissed")
        done = outbox.approve_action(self.root, reader=lambda _asked: other, interactive=True, out=io.StringIO())  # the terminal names no task: as before
        self.assertEqual((done["approved"], self.state(other)), (True, "approved"))

    def test_the_check_belongs_to_the_core_and_does_not_touch_the_entry(self) -> None:
        self.new(kind="rca")
        code = self.hold('sqlcmd -S s -Q "SELECT 1"')
        before = approvals.find(self.root, code, 10, file=approvals.ACTIONS)
        outbox.check_code(self.root, code)
        self.assertEqual(approvals.find(self.root, code, 10, file=approvals.ACTIONS), before)
        with self.assertRaises(outbox.WrongCode):
            outbox.check_code(self.root, "NOPE00")


class HeldPressOverHttpTests(ActsCase):
    """The page presses Approve with `hold: true` and a `cid`: a wrong code is answered 409 at once, with nothing held; a right one is held."""

    def hold_entry(self, command: str = 'sqlcmd -S s -Q "SELECT 1"') -> str:
        from types import SimpleNamespace
        from core import outbox as ob

        action = SimpleNamespace(system="acmedw-dev", env="dev", verb="write", target="", named=True, zone="", note="")
        return approvals.request(self.root, "vscode", "s1", command, 10, file=approvals.ACTIONS, extra=ob.entry_extra(action, TASK))

    def held_now(self):
        status, data, _ = self.post("/api/held", {})
        return data.get("held") or []

    def test_a_wrong_code_is_answered_at_once_and_nothing_is_held_or_used_up(self) -> None:
        code = self.hold_entry()
        status, data, _ = self.post("/api/act", {"action": "approve-action", "task": TASK, "step": "act", "code": "ZZZZZZ", "cid": CID, "hold": True})
        self.assertEqual(status, 409, data)
        self.assertTrue(data.get("wrong"), data)
        self.assertIn(messages.text("desk.outbox.wrong_code"), data.get("error", ""))
        self.assertEqual(self.held_now(), [])
        self.assertEqual(approvals.find(self.root, code, 10, file=approvals.ACTIONS)["state"], "pending")
        self.assertNotIn(CID, [line.get("cid") for line in self.told if line.get("state") in ("held", "accepted")])

    def test_the_check_step_answers_without_holding_and_a_right_code_is_held_as_before(self) -> None:
        code = self.hold_entry()
        status, data, _ = self.post("/api/act", {"action": "approve-action", "task": TASK, "step": "check", "code": "ZZZZZZ"})
        self.assertEqual((status, data.get("wrong")), (409, True))
        status, data, _ = self.post("/api/act", {"action": "approve-action", "task": TASK, "step": "check", "code": code})
        self.assertEqual((status, data.get("result")), (200, {"ok": True}))
        self.assertEqual(approvals.find(self.root, code, 10, file=approvals.ACTIONS)["state"], "pending")
        status, data, _ = self.post("/api/act", {"action": "approve-action", "task": TASK, "step": "act", "code": code, "cid": CID, "hold": True})
        self.assertEqual(status, 200, data)
        self.assertTrue(data.get("accepted"), data)
        self.assertIsNotNone(data.get("due"), data)  # held: the person can still take it back
        self.assertEqual(approvals.find(self.root, code, 10, file=approvals.ACTIONS)["state"], "pending", "nothing runs before the hold is over")


if __name__ == "__main__":
    unittest.main()
