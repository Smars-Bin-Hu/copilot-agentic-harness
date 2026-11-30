"""Running one finished turn of the super agent (`modules/task/superrun.py`): what is pressed and in which order, the journal lines before and after, once only, the failure rules."""

from __future__ import annotations

import json
import unittest
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional
from unittest import mock

import support  # noqa: F401 - puts the engine on the path
from support import HarnessTestCase

from modules.task import superexec, superhome, superjournal, superrun, taskarchive
from test_superexec import EVERY, SERVED, A, B, closed_row, open_row

MOMENT = datetime(2026, 11, 29, 14, 2, 9, tzinfo=timezone.utc)
TOKEN = "token-of-this-test"
DONE = {"status": "done", "code": 200, "body": {"result": {}}}


def text_of(items: List[Dict[str, Any]]) -> str:
    return "Done.\n<harness-proposals>" + json.dumps(items) + "</harness-proposals>"


def act(task: str, action: str, **more: Any) -> Dict[str, Any]:
    return dict({"kind": "action", "task": task, "action": action}, **more)


class FakeBoard:
    """The rows and the press of a board: what a call does to the rows is given by `effects`, how it ends by `answers`."""

    def __init__(self, *rows: Dict[str, Any]) -> None:
        self.table = list(rows)
        self.calls: List[Dict[str, Any]] = []
        self.effects: Dict[str, Callable[[Dict[str, Any]], None]] = {}
        self.answers: Dict[str, Dict[str, Any]] = {}
        self.raises: Optional[Exception] = None

    def rows(self) -> Dict[str, Any]:
        return {"rows": [dict(one) for one in self.table]}

    def replace(self, name: str, new: Dict[str, Any]) -> None:
        self.table = [new if one["task"] == name else one for one in self.table]

    def press(self, token: str, path: str, body: Dict[str, Any], cid: str, wait: float = 150.0) -> Dict[str, Any]:
        if self.raises is not None:
            raise self.raises
        key = str(body.get("action") or path)
        self.calls.append({"token": token, "path": path, "body": body, "cid": cid, "key": key})
        answer = self.answers.get(key, DONE)
        if answer["status"] == "done" and key in self.effects:
            self.effects[key](body)
        return answer


class RunCase(HarnessTestCase):
    hold = 0  # seconds a send, steer, reopen or archive is held; 0 presses them at once (the hold has its own tests in test_superundo)

    def setUp(self) -> None:
        super().setUp()
        self.board = FakeBoard()
        self.sleeps: List[float] = []
        patch = mock.patch.object(taskarchive, "remembered", lambda root: "/archive")  # the folder the person remembered
        patch.start()
        self.addCleanup(patch.stop)

    def runner(self) -> superrun.Runner:
        return superrun.Runner(self.root, self.board.press, self.board.rows, served=lambda: SERVED, now=lambda: MOMENT, sleep=self.sleeps.append, hold=self.hold)

    def go(self, words: str, items: List[Any], kind: str = "ask", token: Optional[str] = TOKEN, turn: str = "t1") -> List[Dict[str, Any]]:
        return self.runner().run(turn, kind, words, text_of(items), token=token)

    def lines(self) -> List[Dict[str, Any]]:
        return [one for one in superjournal.read(self.root, superhome.local_day(MOMENT))["lines"] if one["kind"] == "did"]

    def keys(self) -> List[str]:
        return [call["key"] + ":" + call["body"].get("task", "") for call in self.board.calls]


class JournalTests(RunCase):
    def test_every_pressed_entry_has_a_start_and_an_end_line_with_the_same_cid_and_a_send_holds_its_text(self) -> None:
        self.board.table = [open_row(A, chat={"bound": True}), open_row(B)]
        found = self.go(f"tell {A} to rerun, and pause {B}", [{"kind": "send", "task": A, "text": "please rerun the load"}, act(B, "pause")])
        self.assertEqual([one["status"] for one in found], ["done", "done"])
        lines = self.lines()
        self.assertEqual([(one["state"], one["cid"]) for one in lines], [("start", found[0]["cid"]), ("done", found[0]["cid"]), ("start", found[1]["cid"]), ("done", found[1]["cid"])])
        first = lines[0]
        self.assertEqual((first["kind"], first["act"], first["task"], first["by"], first["text"]), ("did", "send", A, "super", "please rerun the load"))
        self.assertEqual(lines[2]["act"], "pause")
        self.assertNotIn("text", lines[2])
        self.assertEqual((found[0]["sent"], "sent" in found[1]), ("please rerun the load", False))  # the card shows what really went, from the same text as the start line
        self.assertNotIn(TOKEN, json.dumps(lines))
        self.assertEqual({call["token"] for call in self.board.calls}, {TOKEN})
        self.assertEqual(sorted(found[0]), sorted(["n", "cid", "kind", "task", "action", "verdict", "why", "status", "said", "at", "sent"]))  # `sent`: a send's text as it went

    def test_the_same_turn_run_twice_presses_nothing_the_second_time_and_gives_the_same_states(self) -> None:
        self.board.table = [open_row(A)]
        first = self.go(f"pause {A}", [act(A, "pause")])
        again = self.go(f"pause {A}", [act(A, "pause")])
        self.assertEqual(len(self.board.calls), 1)
        self.assertEqual([one["status"] for one in first], ["done"])
        self.assertEqual([one["status"] for one in again], ["done"])
        self.assertEqual(len(self.lines()), 2)

    def test_a_start_line_with_no_end_is_unknown_and_not_pressed(self) -> None:
        self.board.table = [open_row(A)]
        superjournal.append(self.root, "did", moment=MOMENT, state="start", by="super", task=A, act="pause", cid=superexec.cid_of("t1", 0))
        found = self.go(f"pause {A}", [act(A, "pause")])
        self.assertEqual((found[0]["status"], self.board.calls), ("unknown", []))

    def test_the_end_line_names_the_task_and_the_act_so_a_reader_can_tell_a_send_that_went_out(self) -> None:
        self.board.table = [open_row(A, chat={"bound": True}), open_row(B, chat={"bound": True})]
        self.board.answers["/api/super/send"] = {"status": "failed", "code": 200, "body": {"ok": False, "why": "asleep"}}
        self.go(f"tell {A} to rerun", [{"kind": "send", "task": A, "text": "please rerun"}])
        self.assertEqual([(one["state"], one["act"], one["task"]) for one in self.lines()], [("start", "send", A), ("failed", "send", A)])

    def test_a_second_run_tells_what_was_pressed_as_it_ended_whatever_the_rows_say_now(self) -> None:
        self.board.table = [open_row(A)]
        self.board.answers["accept"] = {"status": "failed", "code": 409, "body": {"error": "no"}}
        first = self.go(f"accept {A}, then archive {A}", [act(A, "accept"), act(A, "archive")])
        self.assertEqual([one["status"] for one in first], ["failed", "skipped"])
        self.board.replace(A, closed_row(A))  # the person closed it since: the archive alone would be allowed now
        self.board.answers.pop("accept")
        slept = len(self.sleeps)
        again = self.go(f"accept {A}, then archive {A}", [act(A, "accept"), act(A, "archive")])
        self.assertEqual([(one["verdict"], one["status"]) for one in again][0], ("do", "failed"))
        self.assertEqual(again[1]["status"], "skipped")  # the step before it failed in the first run: still not pressed
        self.assertEqual(self.keys(), [f"accept:{A}"])
        self.assertEqual(len(self.sleeps), slept)  # and no waiting for rows either

    def test_a_journal_that_cannot_be_read_presses_nothing(self) -> None:
        self.board.table = [open_row(A)]
        with mock.patch.object(superjournal, "read", lambda root, key: {"lines": [], "bad": 0, "problem": "big"}):
            found = self.go(f"pause {A}", [act(A, "pause")])
        self.assertEqual((found[0]["status"], self.board.calls), ("unknown", []))

    def test_a_failure_gives_the_boards_reason_in_one_line_and_an_end_line_with_it(self) -> None:
        self.board.table = [open_row(A)]
        self.board.answers["pause"] = {"status": "failed", "code": 409, "body": {"error": "chat is\nbusy " + "x" * 400}}
        found = self.go(f"pause {A}", [act(A, "pause")])
        self.assertEqual(found[0]["status"], "failed")
        self.assertTrue(found[0]["said"].startswith("chat is busy x") and len(found[0]["said"]) <= 300 and "\n" not in found[0]["said"])
        self.assertEqual(self.lines()[-1]["state"], "failed")
        self.board.answers["pause"] = {"status": "not-applied", "code": 409, "body": {"error": "already"}}
        self.assertEqual(self.go(f"pause {A}", [act(A, "pause")], turn="t2")[0]["status"], "not-applied")


class OrderTests(RunCase):
    def test_accept_then_archive_presses_the_archive_only_after_the_accept_ended_and_the_rows_show_it_closed(self) -> None:
        self.board.table = [open_row(A)]
        self.board.effects["accept"] = lambda body: self.board.replace(A, closed_row(A))
        found = self.go(f"accept {A}, then archive {A}", [act(A, "accept"), act(A, "archive")])
        self.assertEqual([(one["verdict"], one["status"]) for one in found], [("do", "done"), ("do", "done")])
        self.assertEqual(self.keys(), [f"accept:{A}", "/api/archive:"])
        self.assertEqual(self.board.calls[1]["body"]["tasks"], [A])

    def test_when_the_accept_fails_the_archive_is_skipped(self) -> None:
        self.board.table = [open_row(A)]
        self.board.answers["accept"] = {"status": "failed", "code": 409, "body": {"error": "no"}}
        found = self.go(f"accept {A}, then archive {A}", [act(A, "accept"), act(A, "archive")])
        self.assertEqual([one["status"] for one in found], ["failed", "skipped"])
        self.assertEqual(self.keys(), [f"accept:{A}"])
        self.assertEqual(len(self.lines()), 2)

    def test_stop_and_put_it_aside_on_a_working_task_presses_both_in_order(self) -> None:
        self.board.table = [open_row(A, state="working")]
        self.board.effects["/api/stop"] = lambda body: self.board.replace(A, open_row(A))
        found = self.go(f"stop {A} and put it aside", [act(A, "stop"), act(A, "pause")])
        self.assertEqual([one["status"] for one in found], ["done", "done"])
        self.assertEqual(self.keys(), [f"/api/stop:{A}", f"pause:{A}"])

    def test_a_wait_entry_is_judged_again_a_few_times_while_the_rows_lag(self) -> None:
        self.board.table = [open_row(A)]
        late = {"left": 3}

        def accepted(body: Dict[str, Any]) -> None:
            late["left"] = 3

        original = self.board.rows

        def lagging() -> Dict[str, Any]:
            if self.board.calls and late["left"] > 0:  # the rows show the old state for three looks
                late["left"] -= 1
                return {"rows": [open_row(A)]}
            if self.board.calls:
                return {"rows": [closed_row(A)]}
            return original()

        self.board.rows = lagging  # type: ignore[method-assign]
        found = self.go(f"accept {A}, then archive {A}", [act(A, "accept"), act(A, "archive")])
        self.assertEqual([one["status"] for one in found], ["done", "done"], found)
        self.assertTrue(self.sleeps)

    def test_a_send_to_a_paused_task_resumes_waits_until_unpaused_then_sends(self) -> None:
        self.board.table = [open_row(A, paused_since="2026-11-29T10:00:00+00:00", chat={"bound": True})]
        looks = {"n": 0}

        def resumed(body: Dict[str, Any]) -> None:
            looks["n"] = 0
            self.board.replace(A, open_row(A, paused_since="2026-11-29T10:00:00+00:00", chat={"bound": True}))

        original = self.board.rows

        def slow() -> Dict[str, Any]:
            if any(call["key"] == "resume" for call in self.board.calls):
                looks["n"] += 1
                if looks["n"] >= 3:
                    return {"rows": [open_row(A, chat={"bound": True})]}
            return original()

        self.board.effects["resume"] = resumed
        self.board.rows = slow  # type: ignore[method-assign]
        found = self.go(f"tell {A} to go on", [{"kind": "send", "task": A, "text": "go on"}])
        self.assertEqual(found[0]["status"], "done")
        self.assertEqual(self.keys(), [f"resume:{A}", f"/api/super/send:{A}"])
        self.assertEqual(self.board.calls[0]["cid"], found[0]["cid"])
        self.assertEqual(self.board.calls[1]["cid"], superexec.cid_of("t1", "0.1"))
        self.assertEqual([one["state"] for one in self.lines()], ["start", "done"])

    def test_still_paused_after_the_wait_fails_the_entry_and_the_send_is_not_pressed(self) -> None:
        self.board.table = [open_row(A, paused_since="2026-11-29T10:00:00+00:00", chat={"bound": True})]
        found = self.go(f"tell {A} to go on", [{"kind": "send", "task": A, "text": "go on"}])
        self.assertEqual((found[0]["status"], self.keys()), ("failed", [f"resume:{A}"]))
        self.assertIn("paused", found[0]["said"])
        self.assertEqual(self.lines()[-1]["state"], "failed")
        self.assertGreaterEqual(sum(self.sleeps), 15)

    def test_a_failed_entry_stops_the_later_entries_of_its_task_only(self) -> None:
        self.board.table = [open_row(A, chat={"bound": True}), open_row(B)]
        self.board.press = self.selective  # type: ignore[method-assign]
        items = [act(A, "pause"), {"kind": "send", "task": A, "text": "hello"}, act(B, "pause")]
        found = self.go(f"pause {A}, tell {A} hello, pause {B}", items)
        self.assertEqual([one["status"] for one in found], ["failed", "skipped", "done"])
        self.assertEqual([call["body"]["task"] for call in self.board.calls], [A, B])
        self.assertNotIn(found[1]["cid"], [one["cid"] for one in self.lines()])  # the skipped one wrote no line

    def selective(self, token: str, path: str, body: Dict[str, Any], cid: str, wait: float = 150.0) -> Dict[str, Any]:
        """A board that refuses everything for A and does the rest."""
        self.board.calls.append({"token": token, "path": path, "body": body, "cid": cid, "key": body.get("action", path)})
        return {"status": "failed", "code": 409, "body": {"error": "no"}} if body.get("task") == A else DONE


class FileTests(RunCase):
    def test_a_done_save_report_carries_the_file_and_other_results_do_not(self) -> None:
        self.board.table = [open_row(A), open_row(B)]
        self.board.answers["/api/report/save"] = {"status": "done", "code": 200, "body": {"result": {"file": f".workspace/reports/tasks/{A}/x.html", "name": "x.html"}}}
        found = self.go(f"save a report of {A}, pause {B}", [act(A, "save report"), act(B, "pause")])
        self.assertEqual((found[0]["status"], found[0]["file"]), ("done", f".workspace/reports/tasks/{A}/x.html"))
        self.assertEqual((found[1]["status"], "file" in found[1]), ("done", False))

    def test_a_file_that_is_not_a_short_string_is_ignored_and_a_failure_has_none(self) -> None:
        self.board.table = [open_row(A)]
        for value in (5, ["x"], "", "x" * 301, None):
            self.board.answers["/api/report/save"] = {"status": "done", "code": 200, "body": {"result": {"file": value}}}
            self.assertNotIn("file", self.go(f"save a report of {A}", [act(A, "save report")], turn=f"t{value!r}")[0])
        self.board.answers["/api/report/save"] = {"status": "failed", "code": 409, "body": {"error": "no", "result": {"file": "a.html"}}}
        failed = self.go(f"save a report of {A}", [act(A, "save report")], turn="tfail")[0]
        self.assertEqual((failed["status"], "file" in failed), ("failed", False))


class RefusalTests(RunCase):
    def test_no_token_presses_nothing_and_the_entries_are_cards(self) -> None:
        self.board.table = [open_row(A)]
        found = self.go(f"pause {A}", [act(A, "pause")], token=None)
        self.assertEqual((found[0]["verdict"], found[0]["why"], found[0]["status"], self.board.calls, self.lines()), ("card", "unpaired", "", [], []))

    def test_a_board_that_answers_unpaired_or_busy_gives_a_card_and_no_dangling_start_line(self) -> None:
        self.board.table = [open_row(A)]
        for turn, word in (("t1", "unpaired"), ("t2", "busy")):
            self.board.answers["pause"] = {"status": word, "code": 0, "body": {}}
            found = self.go(f"pause {A}", [act(A, "pause")], turn=turn)
            self.assertEqual((found[0]["verdict"], found[0]["why"], found[0]["status"]), ("card", word, ""))
        self.assertEqual([one["state"] for one in self.lines()], ["start", "not-applied", "start", "not-applied"])

    def test_once_the_board_says_unpaired_the_rest_are_cards_with_no_press_and_no_line(self) -> None:
        self.board.table = [open_row(A), open_row(B)]
        self.board.answers["pause"] = {"status": "unpaired", "code": 0, "body": {}}
        found = self.go(f"pause {A} and {B}", [act(A, "pause"), act(B, "pause")])
        self.assertEqual([(one["verdict"], one["why"], one["status"]) for one in found], [("card", "unpaired", ""), ("card", "unpaired", "")])
        self.assertEqual((len(self.board.calls), [one["state"] for one in self.lines()]), (1, ["start", "not-applied"]))

    def test_a_summary_turn_presses_nothing_and_writes_no_line(self) -> None:
        self.board.table = [open_row(A)]
        found = self.go(f"pause {A}", [act(A, "pause")], kind="summary")
        self.assertEqual((found[0]["verdict"], found[0]["status"], self.board.calls, self.lines()), ("card", "", [], []))

    def test_a_proposal_for_a_task_the_words_do_not_name_is_pressed(self) -> None:
        self.board.table = [open_row(A), open_row(B)]
        found = self.go(f"pause {A}", [act(B, "pause")])
        self.assertEqual((found[0]["verdict"], found[0]["why"], len(self.board.calls)), ("do", "", 1))

    def test_a_turn_with_no_block_gives_no_result(self) -> None:
        self.assertEqual(self.runner().run("t1", "ask", "hi", "no block here", token=TOKEN), [])


class LimitTests(RunCase):
    def test_a_turn_of_twelve_items_never_presses_more_than_twelve(self) -> None:
        names = [f"orders-job-{number:02d}" for number in range(12)]
        self.board.table = [open_row(name) for name in names]
        found = self.go("pause all", [act(name, "pause") for name in names])
        self.assertEqual(len(found), 12)
        self.assertLessEqual(len(self.board.calls), superrun.MAX_PRESSES)
        self.assertEqual(len(self.board.calls), 12)

    def test_an_entry_that_would_pass_the_limit_is_a_card(self) -> None:
        self.board.table = [open_row(A)]
        runner = self.runner()
        runner.presses = superrun.MAX_PRESSES
        entry = superexec.decide("ask", f"pause {A}", [act(A, "pause")], self.board.table, SERVED, "t1")[0]
        self.assertEqual(runner.work("t1", entry, TOKEN, set())["why"], "limit")


class RaisingTests(RunCase):
    def test_a_press_that_raises_is_a_failed_entry_not_an_exception(self) -> None:
        self.board.table = [open_row(A)]
        self.board.raises = RuntimeError("socket gone")
        found = self.go(f"pause {A}", [act(A, "pause")])
        self.assertEqual((found[0]["status"], found[0]["said"]), ("failed", "socket gone"))
        self.assertEqual(self.lines()[-1]["state"], "failed")

    def test_rows_that_cannot_be_read_give_an_empty_list(self) -> None:
        def broken() -> Dict[str, Any]:
            raise OSError("no rows")

        found = superrun.Runner(self.root, self.board.press, broken, now=lambda: MOMENT, sleep=lambda _s: None).run("t1", "ask", "pause x", text_of([act(A, "pause")]), token=TOKEN)
        self.assertEqual((found, self.board.calls), ([], []))


if __name__ == "__main__":
    unittest.main()
