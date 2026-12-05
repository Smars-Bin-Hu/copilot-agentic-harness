"""1.9.x, delivery 3a: calls with a `cid` are answered "accepted" at once and their outcome comes as an `acts` event (`boardacts`, `statehub.Hub.announce`)."""

from __future__ import annotations

import http.client
import json
import sys
import threading
import time
import unittest
from typing import Any, Dict, List
from unittest import mock

from taskcase import TASK
from test_boardserve import ServeCase
from test_boardstream import FakeHub, HubCase

from core import config, meter
from modules.task import autorun, boardacts, boardserve, statehub, task as task_ops

CID = "c-0123456789abcdef"


def wait_for(check: Any, limit: float = 5.0) -> bool:
    end = time.monotonic() + limit
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.01)
    return False


class ActsCase(HubCase):
    def make_link(self) -> Any:
        self.told: List[Dict[str, Any]] = []

        def announce(hub: FakeHub, line: Dict[str, Any]) -> int:
            self.told.append(line)
            return 0

        self.boards: List[Any] = []
        original = boardserve.Board.start_hub

        def start_hub(board: Any) -> None:
            self.boards.append(board)
            original(board)

        for patch in (mock.patch.object(FakeHub, "announce", announce, create=True), mock.patch.object(boardserve.Board, "start_hub", start_hub)):
            patch.start()
            self.addCleanup(patch.stop)
        return super().make_link()

    def frozen(self) -> None:
        """The page holds the time it was made: stop the clock every module reads (`core.paths.utc_now`, however it was imported), so two pages of one moment can be compared whole."""
        from core import paths
        original, fixed = paths.utc_now, "2026-11-29T12:00:00+00:00"
        for module in list(sys.modules.values()):
            if getattr(module, "utc_now", None) is original:
                patch = mock.patch.object(module, "utc_now", lambda: fixed)
                patch.start()
                self.addCleanup(patch.stop)

    def post(self, path: str, body: Dict[str, Any]) -> Any:
        return self.request("POST", path, body, cookie=self.pair())

    def token(self) -> str:
        """The pairing token of the test's browser (the cookie's value)."""
        return self.pair().split("=", 1)[1]

    def outcome(self, cid: str = CID) -> Dict[str, Any]:
        self.assertTrue(wait_for(lambda: any(line.get("cid") == cid and line.get("state") != "accepted" for line in self.told)), self.told)  # 1.9.x step 51: "accepted" comes first, then the outcome
        return [line for line in self.told if line.get("cid") == cid and line.get("state") != "accepted"][-1]


class AcceptedTests(ActsCase):
    def test_a_refused_call_is_accepted_at_once_and_fails_by_event_with_the_reason(self) -> None:
        status, data, _ = self.post("/api/act", {"action": "dismiss action", "task": TASK, "code": "ZZZZZZ", "step": "act", "cid": CID})
        self.assertEqual((status, data.get("accepted"), data.get("cid")), (200, True, CID))
        self.assertNotIn("error", data)
        line = self.outcome()
        self.assertEqual(line["state"], "failed")
        self.assertTrue(line["why"])
        old = self.post("/api/act", {"action": "dismiss action", "task": TASK, "code": "ZZZZZZ", "step": "act"})  # the same call with no cid: the old answer, the same reason
        self.assertEqual(old[0], 409)
        self.assertEqual(old[1]["error"], line["why"])

    def test_a_done_call_says_done_with_the_result_and_stamps_the_task(self) -> None:
        status, data, _ = self.post("/api/draft", {"task": TASK, "op": "add", "text": "a note", "cid": CID})
        self.assertEqual((status, data.get("accepted")), (200, True))
        line = self.outcome()
        self.assertEqual(line["state"], "done")
        self.assertEqual(line["result"]["saved"], True)
        self.assertEqual([item["text"] for item in line["result"]["items"]], ["a note"])
        self.assertIn(CID, self.board_acts().cids_of(boardserve.Board.row_name(TASK)))
        self.assertIn(boardserve.Board.row_name(TASK), [name for name, _part in self.hub.touched])  # the hub is told so the row is built with the cid

    def test_pause_and_resume_are_taken_and_say_how_they_ended(self) -> None:
        for number, action in enumerate(("pause", "resume")):
            cid = "c-%016x" % (number + 7)
            status, data, _ = self.post("/api/act", {"action": action, "task": TASK, "step": "act", "cid": cid})
            self.assertEqual((status, data.get("accepted"), data.get("cid")), (200, True, cid))
            line = self.outcome(cid)
            self.assertEqual(line["state"], "done", line)  # the same function as the terminal's `task pause` / `task resume`
        self.assertIn("c-%016x" % 8, self.board_acts().cids_of(boardserve.Board.row_name(TASK)))

    def test_accepted_comes_first_with_everything_a_page_needs_to_draw_the_intent(self) -> None:
        status, data, _ = self.post("/api/act", {"action": "pause", "task": TASK, "step": "act", "cid": CID})
        self.assertEqual((status, data.get("accepted")), (200, True))
        self.outcome()
        lines = [line for line in self.told if line.get("cid") == CID]
        self.assertEqual([line["state"] for line in lines], ["accepted", "done"])
        taken = lines[0]
        self.assertEqual((taken["task"], taken["action"], taken["class"], taken["by"]), (TASK, "pause", 3, "page"))
        self.assertNotIn("result", taken)  # memory only, nothing of the work in it

    def test_a_refusal_because_the_state_had_changed_is_not_applied_not_failed(self) -> None:
        self.post("/api/act", {"action": "pause", "task": TASK, "step": "act", "cid": "c-%016x" % 1})
        self.assertEqual(self.outcome("c-%016x" % 1)["state"], "done")
        self.post("/api/act", {"action": "pause", "task": TASK, "step": "act", "cid": "c-%016x" % 2})  # it is paused already
        line = self.outcome("c-%016x" % 2)
        self.assertEqual(line["state"], "not-applied", line)
        self.assertTrue(line["why"])
        self.assertNotIn("c-%016x" % 2, self.board_acts().cids_of(boardserve.Board.row_name(TASK)))  # nothing changed, so the row names no call
        old = self.post("/api/act", {"action": "pause", "task": TASK, "step": "act"})  # the old answer is the same refusal, as it always was
        self.assertEqual((old[0], old[1]["error"]), (409, line["why"]))

    def test_a_not_applied_send_carries_the_fallback_words_as_a_failure_does(self) -> None:
        from modules.task import common
        board = mock.Mock()
        seen: List[Dict[str, Any]] = []
        board.hub.announce = seen.append
        acts = boardacts.Acts(board)

        def work() -> Any:
            try:
                raise common.StateRefused("The chat changed.")
            except common.CommandError as error:
                return 409, {"error": str(error), "fallback": "the typed words"}, [], False

        acts.start(CID, {"task": "t"}, work, path="/api/send")
        self.assertTrue(wait_for(lambda: len(seen) >= 2))
        self.assertEqual((seen[1]["state"], seen[1]["fallback"]), ("not-applied", "the typed words"))

    def test_a_refusal_that_is_not_about_the_state_stays_failed(self) -> None:
        self.post("/api/act", {"action": "dismiss action", "task": TASK, "code": "ZZZZZZ", "step": "act", "cid": CID})
        self.assertEqual(self.outcome()["state"], "failed")

    def test_a_refusal_caught_inside_the_work_does_not_turn_a_later_failure_into_not_applied(self) -> None:
        from modules.task import common
        board = mock.Mock()
        seen: List[Dict[str, Any]] = []
        board.hub.announce = seen.append
        acts = boardacts.Acts(board)

        def work() -> Any:
            try:
                raise common.StateRefused("it is paused already")
            except common.CommandError:
                pass
            return 409, {"error": "a different failure"}, [], False

        acts.start(CID, {"task": "t"}, work, path="/api/act")
        self.assertTrue(wait_for(lambda: len(seen) >= 2))
        self.assertEqual(seen[1]["state"], "failed")
        same = {"n": 0}

        def work_same() -> Any:
            same["n"] += 1
            try:
                raise common.StateRefused("it is paused already")
            except common.CommandError as error:
                return 409, {"error": str(error)}, [], False

        acts.start("c-00000000000000bb", {"task": "t"}, work_same, path="/api/act")
        self.assertTrue(wait_for(lambda: len(seen) >= 4))
        self.assertEqual(seen[3]["state"], "not-applied")

    def test_a_vslink_refusal_re_raised_on_the_act_thread_is_a_state_refusal(self) -> None:
        from modules.task import common, vslink
        common.state_refusal_clear()
        with self.assertRaises(vslink.Refused):
            raise vslink._reraise(vslink.Refused("not-busy"))
        self.assertTrue(common.state_refusal_taken("whatever the page is told"))
        common.state_refusal_clear()
        with self.assertRaises(vslink.Refused):
            raise vslink._reraise(vslink.Refused("timeout"))
        self.assertFalse(common.state_refusal_taken(""))

    def test_a_real_dispatch_refused_because_the_chat_is_not_busy_is_marked_on_the_act_thread(self) -> None:
        import tempfile
        from pathlib import Path
        from modules.task import common, vslink
        link = vslink.VsLink(Path(tempfile.mkdtemp()), enabled=True, persist=False)
        link.ready = True
        link.bound["t1"] = {"session": "s1"}
        link.sessions["s1"] = {"status": 1}  # idle: nothing to steer
        seen: List[Any] = []

        def act() -> None:
            common.state_refusal_clear()
            try:
                link.dispatch("steer", "t1", "hi")
            except vslink.Refused as error:
                seen.append((error.why, common.state_refusal_taken("whatever the page is told")))

        thread = threading.Thread(target=act)
        thread.start()
        thread.join(10)
        self.assertEqual(seen, [("not-busy", True)])

    def test_the_super_agent_calls_start_itself_and_every_page_is_told_by_super(self) -> None:
        board = mock.Mock()
        seen: List[Dict[str, Any]] = []
        board.hub.announce = seen.append
        acts = boardacts.Acts(board)
        self.assertTrue(acts.start("c-00000000000000aa", {"task": "job1", "action": "pause"}, lambda: (200, {"result": {}}, [], False), path="/api/act", by="super"))
        self.assertTrue(wait_for(lambda: len(seen) >= 2))
        self.assertEqual((seen[0]["state"], seen[0]["by"], seen[0]["task"], seen[0]["class"]), ("accepted", "super", "job1", 3))

    def test_the_super_views_refusal_is_a_failed_line_with_its_why_and_the_whole_answer(self) -> None:
        body = {"task": "no-such-task", "text": "hello"}
        status, data, _ = self.post("/api/super/send", dict(body, cid=CID))
        self.assertEqual((status, data.get("accepted"), data.get("cid")), (200, True, CID))
        line = self.outcome()
        old = self.post("/api/super/send", body)[1]  # the same call with no cid: the old answer, ok false with the same why
        self.assertIs(old.get("ok"), False)
        self.assertEqual((line["state"], line["why"], line["status"]), ("failed", old["why"], 200))
        self.assertEqual(line["answer"], {key: value for key, value in old.items() if key != "language"})  # the real handler adds the page's language to an answer; the event carries what the work answered
        self.assertNotIn(CID, self.board_acts().cids_of(boardserve.Board.row_name(TASK)))

    def test_the_history_panels_call_is_answered_whole_and_touches_no_task(self) -> None:
        status, data, _ = self.post("/api/super/history/act", {"day": "2020-01-02", "action": "archive", "cid": CID})
        self.assertEqual((status, data.get("accepted")), (200, True))
        line = self.outcome()
        self.assertEqual(self.hub.touched, [])  # (the call with no cid below touches every task, as it always did)
        old = self.post("/api/super/history/act", {"day": "2020-01-02", "action": "archive"})[1]
        self.assertEqual(line["answer"], {key: value for key, value in old.items() if key != "language"})
        self.assertEqual(line["state"], "done" if old.get("ok") else "failed")

    def test_a_call_with_no_cid_or_a_bad_one_gets_the_old_answer(self) -> None:
        for body in ({"task": TASK, "op": "add", "text": "x"}, {"task": TASK, "op": "add", "text": "y", "cid": "c-short"}, {"task": TASK, "op": "add", "text": "z", "cid": 5}):
            status, data, _ = self.post("/api/draft", body)
            self.assertEqual(status, 200)
            self.assertNotIn("accepted", data)
            self.assertEqual(data["result"]["saved"], True)
        self.assertEqual(self.told, [])

    def test_a_preview_a_read_and_an_other_action_are_not_taken(self) -> None:
        for path, body in (("/api/act", {"action": "dismiss action", "task": TASK, "code": "ZZZZZZ", "step": "preview"}),
                           ("/api/act", {"action": "promote", "task": TASK, "step": "act"}),
                           ("/api/close", {"task": TASK, "step": "preview"}),
                           ("/api/close", {"task": TASK, "step": "steps"}),
                           ("/api/archive", {"tasks": [TASK], "step": "preview"}),
                           ("/api/send", {"task": TASK, "kind": "answer", "body": "x", "step": "preview"}),
                           ("/api/batch", {"task": TASK, "step": "preview", "codes": []}),
                           ("/api/draft", {"task": TASK, "op": "list"})):
            status, data, _ = self.post(path, dict(body, cid=CID))
            self.assertNotIn("accepted", data, path)
        self.assertEqual(self.told, [])

    def test_batch_c_a_title_a_file_change_and_off_work_are_taken_and_say_how_they_ended(self) -> None:
        title = {"task": TASK, "title": "A new name"}
        status, data, _ = self.post("/api/title", dict(title, cid=CID))
        self.assertEqual((status, data.get("accepted")), (200, True))
        self.assertEqual(self.outcome()["state"], "done")
        cid = "c-%016x" % 21
        status, data, _ = self.post("/api/fileop", {"task": TASK, "op": "delete", "path": "NOPE.md", "cid": cid})  # a change of a file that is not there: the same refusal the old call gives
        self.assertEqual((status, data.get("accepted")), (200, True))
        line = self.outcome(cid)
        old = self.post("/api/fileop", {"task": TASK, "op": "delete", "path": "NOPE.md"})
        self.assertEqual((line["state"], old[0], line["why"]), ("failed", 409, old[1]["error"]))
        cid = "c-%016x" % 22
        status, data, _ = self.post("/api/act", {"action": "offwork", "task": "", "step": "act", "cid": cid})  # names no task: every task
        self.assertEqual((status, data.get("accepted")), (200, True))
        self.assertIn(self.outcome(cid)["state"], ("done", "failed"))
        cid = "c-%016x" % 23
        self.assertEqual(self.post("/api/fileop", {"task": TASK, "op": "raw", "path": "TASK.MD", "cid": cid})[1].get("accepted"), None)  # reading a file is a read: the old answer
        self.assertEqual(self.post("/api/draft", {"task": TASK, "op": "delete", "id": "none", "cid": "c-%016x" % 24})[1].get("accepted"), True)
        self.assertEqual(self.outcome("c-%016x" % 24)["state"], "failed")

    def test_the_meter_counts_done_failed_and_the_calls_answered_the_old_way(self) -> None:
        deadline = time.time() + 10
        while not meter.enabled() and time.time() < deadline:
            time.sleep(0.02)
        self.assertTrue(meter.enabled())
        rows = lambda: {row["name"]: row for row in meter.snapshot()["rows"]}  # noqa: E731
        before = {name: rows().get(name, {"n": 0})["n"] for name in ("acts.done", "acts.failed", "acts.fallback")}
        self.post("/api/draft", {"task": TASK, "op": "add", "text": "m", "cid": CID})
        self.outcome()
        self.post("/api/act", {"action": "dismiss action", "task": TASK, "code": "ZZZZZZ", "step": "act", "cid": "c-%016x" % 77})
        self.outcome("c-%016x" % 77)
        self.assertTrue(wait_for(lambda: rows().get("acts.failed", {"n": 0})["n"] == before["acts.failed"] + 1))
        self.assertEqual(rows()["acts.done"]["n"], before["acts.done"] + 1)
        self.assertIn("acts.running", rows())  # watched: calls being worked out now
        with mock.patch.object(boardacts, "RUNNING_MAX", 0):
            self.assertNotIn("accepted", self.post("/api/draft", {"task": TASK, "op": "add", "text": "old", "cid": "c-%016x" % 78})[1])
        self.assertEqual(rows()["acts.fallback"]["n"], before["acts.fallback"] + 1)

    def test_the_same_cid_twice_is_worked_out_once(self) -> None:
        body = {"task": TASK, "op": "add", "text": "once", "cid": CID}
        first = self.post("/api/draft", body)[1]
        second = self.post("/api/draft", body)[1]
        self.assertEqual((first.get("accepted"), second.get("accepted")), (True, True))
        self.outcome()
        time.sleep(0.2)
        self.assertEqual(len([line for line in self.told if line.get("cid") == CID and line.get("state") != "accepted"]), 1)
        self.assertEqual(len([line for line in self.told if line.get("cid") == CID and line.get("state") == "accepted"]), 1)  # taken once: one "accepted" too
        self.assertEqual(len(self.post("/api/draft", {"task": TASK, "op": "list"})[1]["result"]["items"]), 1)

    def test_an_unpaired_browser_is_refused_the_old_way(self) -> None:
        status, data, _ = self.request("POST", "/api/draft", {"task": TASK, "op": "add", "text": "x", "cid": CID})
        self.assertEqual(status, 403)
        self.assertTrue(data.get("unpaired"))
        self.assertEqual(self.told, [])

    def board_acts(self) -> Any:
        return self.boards[0].acts


class PressTests(ActsCase):
    """`Board.press`: the board presses a button for the super agent, as a paired page's call with a `cid` does."""

    def press(self, path: str, data: Dict[str, Any], cid: str = CID, token: str = "") -> Dict[str, Any]:
        return self.boards[0].press(token or self.token(), path, data, cid, wait=10.0)

    def test_a_pause_is_accepted_by_super_then_done_and_the_answer_says_done(self) -> None:
        answer = self.press("/api/act", {"action": "pause", "task": TASK, "step": "act"})
        self.assertEqual((answer["status"], answer["code"]), ("done", 200))
        lines = [line for line in self.told if line.get("cid") == CID]
        self.assertEqual([line["state"] for line in lines], ["accepted", "done"])
        self.assertEqual((lines[0]["by"], lines[0]["task"], lines[0]["action"], lines[0]["class"]), ("super", TASK, "pause", 3))
        self.assertIn(CID, self.boards[0].acts.cids_of(boardserve.Board.row_name(TASK)))

    def test_save_report_writes_the_page_by_super_and_tells_the_file(self) -> None:
        self.frozen()
        board = self.boards[0]
        name = board.saved_report(TASK)[0]
        answer = self.press("/api/report/save", {"task": TASK})
        self.assertEqual((answer["status"], answer["code"]), ("done", 200))
        folder = boardserve.Board.row_name(TASK)
        wanted = f".workspace/reports/tasks/{folder}/{name}"
        self.assertEqual(answer["body"]["result"], {"file": wanted, "name": name})
        self.assertEqual((self.root / wanted).read_text(encoding="utf-8"), board.saved_report(TASK)[1])  # as the download gives it, nothing left out
        lines = [line for line in self.told if line.get("cid") == CID]
        self.assertEqual([line["state"] for line in lines], ["accepted", "done"])
        self.assertEqual((lines[0]["by"], lines[0]["action"], lines[0]["class"]), ("super", "report", 1))

    def test_save_report_needs_a_paired_browser_and_a_task(self) -> None:
        self.assertEqual(self.boards[0].press("nope", "/api/report/save", {"task": TASK}, CID, wait=1.0)["status"], "unpaired")
        status, _data, _ = self.request("POST", "/api/report/save", {"task": TASK})
        self.assertEqual(status, 403)
        failed = self.press("/api/report/save", {"task": ""})
        self.assertEqual(failed["status"], "failed")
        self.assertFalse((self.root / ".workspace" / "reports").exists())

    def test_save_report_refuses_a_target_that_is_a_file_or_a_link_and_writes_nothing_else(self) -> None:
        folder = self.root / ".workspace" / "reports" / "tasks" / boardserve.Board.row_name(TASK)
        for index, make in enumerate(("file", "link")):
            if folder.is_symlink() or folder.is_file():
                folder.unlink()
            folder.parent.mkdir(parents=True, exist_ok=True)
            elsewhere = self.root / f"elsewhere{index}"
            elsewhere.mkdir()
            if make == "file":
                folder.write_text("in the way", encoding="utf-8")
            else:
                try:
                    folder.symlink_to(elsewhere, target_is_directory=True)
                except (OSError, NotImplementedError):
                    self.skipTest("no symbolic links here")
            answer = self.press("/api/report/save", {"task": TASK}, "c-%016x" % (index + 7))
            self.assertEqual((answer["status"], answer["code"]), ("failed", 409), make)
            self.assertTrue(answer["body"]["error"])
            self.assertEqual(list(elsewhere.iterdir()), [], make)
            if make == "file":
                self.assertEqual(folder.read_text(encoding="utf-8"), "in the way")

    def test_save_report_refuses_a_link_where_the_half_written_file_goes(self) -> None:
        board = self.boards[0]
        folder = self.root / ".workspace" / "reports" / "tasks" / boardserve.Board.row_name(TASK)
        folder.mkdir(parents=True, exist_ok=True)
        name = board.saved_report(TASK)[0]
        outside = self.root / "outside.txt"
        outside.write_text("mine", encoding="utf-8")
        try:
            (folder / (name + ".tmp")).symlink_to(outside)
        except (OSError, NotImplementedError):
            self.skipTest("no symbolic links here")
        answer = self.press("/api/report/save", {"task": TASK})
        self.assertEqual((answer["status"], answer["code"]), ("failed", 409))
        self.assertEqual(outside.read_text(encoding="utf-8"), "mine")  # the page did not go through the link
        self.assertFalse((folder / name).exists())
        (folder / (name + ".tmp")).unlink()
        (folder / (name + ".tmp")).write_text("left by a write that stopped", encoding="utf-8")  # a plain leftover is no reason to refuse
        self.assertEqual(self.press("/api/report/save", {"task": TASK}, "c-%016x" % 99)["status"], "done")
        self.assertTrue((folder / name).is_file())

    def test_save_report_is_in_both_tables(self) -> None:
        self.assertEqual(boardacts.describe("/api/report/save", {}), ("report", 1))
        self.assertEqual(self.boards[0].acts.cid_for("/api/report/save", {"task": TASK, "cid": CID}), CID)

    def test_an_unpaired_token_runs_nothing_and_tells_nothing(self) -> None:
        for token in ("not-a-token", ""):
            answer = self.boards[0].press(token, "/api/act", {"action": "pause", "task": TASK, "step": "act"}, CID, wait=1.0)
            self.assertEqual(answer["status"], "unpaired")
        self.assertEqual(self.told, [])
        status, _data, _ = self.post("/api/act", {"action": "resume", "task": TASK, "step": "act"})
        self.assertEqual(status, 409)  # the task was not paused, so the refused press did not pause it

    def test_the_same_cid_twice_does_not_run_the_work_twice(self) -> None:
        body = {"action": "pause", "task": TASK, "step": "act"}
        first = self.press("/api/act", body)
        second = self.press("/api/act", body)
        self.assertEqual((first["status"], second["status"]), ("done", "done"))
        time.sleep(0.2)
        self.assertEqual([line["state"] for line in self.told if line.get("cid") == CID], ["accepted", "done"])

    def test_a_refusal_of_the_handler_comes_back_as_failed_or_not_applied_with_the_boards_words(self) -> None:
        failed = self.press("/api/act", {"action": "dismiss action", "task": TASK, "code": "ZZZZZZ", "step": "act"})
        self.assertEqual((failed["status"], failed["code"]), ("failed", 409))
        self.assertTrue(failed["body"]["error"])
        self.assertEqual(failed["body"]["error"], [line for line in self.told if line.get("state") == "failed"][-1]["why"])
        self.press("/api/act", {"action": "pause", "task": TASK, "step": "act"}, "c-%016x" % 1)
        again = self.press("/api/act", {"action": "pause", "task": TASK, "step": "act"}, "c-%016x" % 2)  # paused already
        self.assertEqual(again["status"], "not-applied")
        self.assertTrue(again["body"]["error"])

    def test_only_what_a_page_call_is_worked_out_behind_for_is_pressed(self) -> None:
        for path, data, cid in (("/api/super/ask", {"text": "hello"}, CID),  # not a button of a task
                                ("/api/act", {"action": "pause", "task": TASK, "step": "preview"}, CID),  # a preview is a read
                                ("/api/act", {"action": "close", "task": TASK, "step": "act"}, CID),  # not an action that is worked out behind
                                ("/api/act", {"action": "pause", "task": TASK, "step": "act"}, "not a cid"), ("/api/act", {"action": "pause", "task": TASK, "step": "act"}, "")):
            self.assertEqual(self.boards[0].press(self.token(), path, data, cid, wait=1.0)["status"], "busy", (path, data, cid))
        self.assertEqual(self.told, [])
        status, _data, _ = self.post("/api/act", {"action": "resume", "task": TASK, "step": "act"})
        self.assertEqual(status, 409)  # nothing was paused

    def test_a_raw_path_failure_gives_its_why_in_the_body(self) -> None:
        answer = self.press("/api/super/send", {"task": "no-such-task", "text": "hello"})
        self.assertEqual((answer["status"], answer["code"]), ("failed", 200))
        self.assertFalse(answer["body"]["ok"])
        self.assertTrue(answer["body"]["why"])


class AutorunAnswersTests(ActsCase):
    """`POST /api/autorun/answers` (AUTORUN-API section 6): class 4 (my decision), a person only, the answer is `{result: <run card>}`."""

    QUESTIONS = "# Open questions\n\n- [ ] Q1 (step 2) Which calendar? | options: Business days / All days | why: the cut-off | took: none\n- [ ] Q2 (step 2) Which file? | took: none\n"

    def setUp(self) -> None:
        super().setUp()
        (self.root / TASK / "TODO.md").write_text("# TODO\n\n- [x] a [check]\n- [?] b\n- [x] c (needs: 2) [check]\n", encoding="utf-8")
        (self.root / TASK / "QUESTIONS.md").write_text(self.QUESTIONS, encoding="utf-8")
        with task_ops.locked(self.root, TASK) as data:
            data["autorun"] = {"state": "questions", "started_at": "2026-12-02T00:00:00+00:00", "picks": {"main_model": "auto", "worker_model": "auto", "compact_percent": "auto", "cost_optimization": True},
                               "relay": {"count": 0, "next_at": "", "last": ""}, "relay_wanted": "", "calls": {}, "claims": {}}

    def test_the_path_is_class_4_and_worked_out_behind_when_it_has_a_cid(self) -> None:
        self.assertIn("/api/autorun/answers", boardacts.PATHS)
        self.assertEqual(boardacts.describe("/api/autorun/answers", {}), ("autorun answers", 4))
        board = mock.Mock()
        board.hub = object()
        self.assertEqual(boardacts.Acts(board).cid_for("/api/autorun/answers", {"cid": CID, "task": TASK, "answers": []}), CID)
        self.assertNotIn("/api/autorun/answers", boardacts.RAW_PATHS, "the answer is `{result}`, as /api/subagents gives it")

    def test_a_call_without_a_cid_answers_with_the_run_card(self) -> None:
        status, data, _ = self.post("/api/autorun/answers", {"task": TASK, "answers": [{"id": "Q1", "option": 1}]})
        self.assertEqual(status, 200, data)
        card = data["result"]
        self.assertEqual((card["autorun"], card["questions_open"]), ("questions", 1))
        self.assertEqual([(item["id"], item["answered"], item["answer"]) for item in card["questions"]], [("Q1", True, "All days"), ("Q2", False, None)])
        status, data, _ = self.post("/api/autorun/answers", {"task": TASK, "answers": [{"id": "Q2", "text": "the 2026 file"}]})
        card = data["result"]
        self.assertEqual((status, card["autorun"], card["questions_open"]), (200, "on", 0))
        self.assertEqual([(step["n"], step["state"]) for step in card["steps"]], [(1, "done"), (2, "todo"), (3, "not_verified")], "the parked step is open again")
        run = self.data()["autorun"]
        self.assertEqual((run["state"], bool(run["relay_wanted"]), run["picks"]["worker_model"]), ("on", True, "auto"))

    def test_a_call_with_a_cid_is_accepted_and_ends_by_an_event_of_class_4(self) -> None:
        status, data, _ = self.post("/api/autorun/answers", {"task": TASK, "answers": [{"id": "Q1", "option": 0}, {"id": "Q2", "text": "x"}], "cid": CID})
        self.assertEqual((status, data.get("accepted"), data.get("cid")), (200, True, CID))
        line = self.outcome()
        self.assertEqual((line["state"], line["result"]["autorun"]), ("done", "on"))
        taken = [item for item in self.told if item.get("cid") == CID][0]
        self.assertEqual((taken["state"], taken["task"], taken["action"], taken["class"]), ("accepted", TASK, "autorun answers", 4))

    def test_the_refusals(self) -> None:
        before = (self.root / TASK / "QUESTIONS.md").read_text(encoding="utf-8")
        for answers in ([{"id": "Q9", "text": "x"}], [{"id": "Q1", "option": 7}], [{"id": "Q1"}], [], "nope"):
            status, data, _ = self.post("/api/autorun/answers", {"task": TASK, "answers": answers})
            self.assertEqual(status, 409, answers)
            self.assertTrue(data["error"])
        self.assertEqual((self.root / TASK / "QUESTIONS.md").read_text(encoding="utf-8"), before)
        self.assertEqual(self.request("POST", "/api/autorun/answers", {"task": TASK, "answers": [{"id": "Q1", "option": 0}]})[0], 403, "an unpaired browser")
        self.assertEqual((self.root / TASK / "QUESTIONS.md").read_text(encoding="utf-8"), before)
        with task_ops.locked(self.root, TASK) as data:
            data.pop("autorun", None)  # 1.9.7 (C9): a run that is off takes answers; a task that never ran does not
        status, data, _ = self.post("/api/autorun/answers", {"task": TASK, "answers": [{"id": "Q1", "option": 0}]})
        self.assertEqual((status, data["error"]), (409, autorun.say("autorun.answer.not_run", name=task_ops.name_of(TASK))))

    def test_an_answer_to_a_question_that_is_answered_already_ends_as_not_applied(self) -> None:
        self.post("/api/autorun/answers", {"task": TASK, "answers": [{"id": "Q1", "option": 0}]})
        status, data, _ = self.post("/api/autorun/answers", {"task": TASK, "answers": [{"id": "Q1", "option": 1}, {"id": "Q2", "text": "x"}], "cid": CID})
        self.assertEqual((status, data.get("accepted")), (200, True))
        line = self.outcome()
        self.assertEqual(line["state"], "not-applied")
        self.assertIn("Q1", line["why"])
        self.assertIn("- [ ] Q2 (step 2) Which file? | took: none\n", (self.root / TASK / "QUESTIONS.md").read_text(encoding="utf-8"), "all or none")


class RealHubTests(ServeCase):
    """The real hub, the real rows and a real stream: the call is accepted, the `acts` line comes with its number, and the row built after it names the call."""

    def make_link(self) -> Any:
        override = config.override_path(self.root, "task")
        override.parent.mkdir(parents=True, exist_ok=True)
        override.write_text(json.dumps({"board": {"core": "hub"}}), encoding="utf-8")
        return None

    def stream(self, cookie: str) -> Any:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        connection.request("POST", "/api/stream", body=json.dumps({"topics": ["rows", "acts"], "since": 0}), headers={"Host": f"127.0.0.1:{self.port}", boardserve.HEADER: "1", "Cookie": cookie})
        response = connection.getresponse()
        self.assertEqual(response.status, 200)
        self.addCleanup(connection.close)
        return response

    def lines(self, response: Any, until: Any, limit: int = 40) -> List[Dict[str, Any]]:
        seen: List[Dict[str, Any]] = []
        for _ in range(limit):
            text = response.readline()
            if not text:
                break
            line = json.loads(text.decode("utf-8"))
            seen.append(line)
            if until(line):
                break
        return seen

    def test_the_acts_line_is_numbered_in_the_stream_and_the_row_names_the_call(self) -> None:
        cookie = self.pair()
        response = self.stream(cookie)
        hello = self.lines(response, lambda line: line.get("t") == "hello")[-1]
        name = boardserve.Board.row_name(TASK)
        self.assertIn(name, hello["snap"]["rows"])
        status, data, _ = self.request("POST", "/api/draft", {"task": TASK, "op": "add", "text": "a note", "cid": CID}, cookie=cookie)
        self.assertEqual((status, data.get("accepted"), data.get("cid")), (200, True, CID))
        seen = self.lines(response, lambda line: line.get("topic") == "rows" and CID in ((line.get("put") or {}).get(name) or {}).get("cids", []))
        both = [line for line in seen if line.get("topic") == "acts"]
        self.assertEqual([line["state"] for line in both], ["accepted", "done"])  # taken, then done, numbered in this order
        self.assertEqual((both[0]["task"], both[0]["action"], both[0]["class"], both[0]["by"]), (TASK, "draft", 1, "page"))
        acts = [line for line in both if line["state"] != "accepted"]
        self.assertEqual(len(acts), 1)
        self.assertEqual((acts[0]["cid"], acts[0]["state"], acts[0]["result"]["saved"]), (CID, "done", True))
        numbers = [line["seq"] for line in seen if line.get("t") == "ev"]
        self.assertEqual(numbers, list(range(hello["seq"] + 1, hello["seq"] + 1 + len(numbers))))  # no gap: the page takes every line
        self.assertEqual(seen[-1]["topic"], "rows")
        self.assertIn(CID, seen[-1]["put"][name]["cids"])

    def test_a_failed_call_is_a_failed_line_and_the_old_call_gives_the_same_words(self) -> None:
        cookie = self.pair()
        response = self.stream(cookie)
        hello = self.lines(response, lambda line: line.get("t") == "hello")[-1]
        body = {"action": "dismiss action", "task": TASK, "code": "ZZZZZZ", "step": "act"}
        self.assertEqual(self.request("POST", "/api/act", dict(body, cid=CID), cookie=cookie)[1].get("accepted"), True)
        line = self.lines(response, lambda one: one.get("topic") == "acts" and one.get("state") != "accepted")[-1]
        self.assertEqual((line["state"], line["cid"]), ("failed", CID))
        self.assertGreater(line["seq"], hello["seq"])  # numbered after the hello; a scan the connecting page asked for may come first
        self.assertEqual(line["why"], self.request("POST", "/api/act", body, cookie=cookie)[1]["error"])


class BoundsTests(unittest.TestCase):
    def test_cid_for_only_takes_what_changes_something(self) -> None:
        board = mock.Mock()
        acts = boardacts.Acts(board)
        board.hub = None
        self.assertEqual(acts.cid_for("/api/draft", {"cid": CID, "op": "add"}), "")  # no hub
        board.hub = object()
        self.assertEqual(acts.cid_for("/api/draft", {"cid": CID, "op": "add"}), CID)
        self.assertEqual(acts.cid_for("/api/confirm", {"cid": CID}), CID)
        self.assertEqual(acts.cid_for("/api/act", {"cid": CID, "action": "accept", "step": "act"}), CID)
        self.assertEqual(acts.cid_for("/api/act", {"cid": CID, "action": "accept", "step": "preview"}), "")
        self.assertEqual(acts.cid_for("/api/act", {"cid": CID, "action": "promote", "step": "act"}), "")
        self.assertEqual(acts.cid_for("/api/send", {"cid": CID, "step": "preview"}), "")
        self.assertEqual(acts.cid_for("/api/send", {"cid": CID, "step": "act"}), CID)  # batch b: a message to the chat, Close, Archive, Pause and Resume, the Super view's own calls
        self.assertEqual(acts.cid_for("/api/close", {"cid": CID}), CID)
        self.assertEqual(acts.cid_for("/api/close", {"cid": CID, "step": "steps"}), "")
        self.assertEqual(acts.cid_for("/api/archive", {"cid": CID, "step": "act"}), CID)
        self.assertEqual(acts.cid_for("/api/archive", {"cid": CID, "step": "preview"}), "")
        self.assertEqual(acts.cid_for("/api/act", {"cid": CID, "action": "pause", "step": "act"}), CID)
        self.assertEqual(acts.cid_for("/api/act", {"cid": CID, "action": "resume", "step": "act"}), CID)
        self.assertEqual(acts.cid_for("/api/act", {"cid": CID, "action": "approve-plan", "step": "act"}), CID)
        self.assertEqual(acts.cid_for("/api/super/send", {"cid": CID, "task": "t", "text": "x"}), CID)
        self.assertEqual(acts.cid_for("/api/super/history/act", {"cid": CID, "day": "2026-01-01", "action": "archive"}), CID)
        self.assertEqual(acts.cid_for("/api/super/ask", {"cid": CID, "text": "x"}), "")  # the super agent's own chat is not a plain action
        self.assertEqual(acts.cid_for("/api/super/route", {"cid": CID, "task": "t"}), "")
        self.assertEqual(acts.cid_for("/api/stop", {"cid": "nope"}), "")
        acts.on = False
        self.assertEqual(acts.cid_for("/api/stop", {"cid": CID}), "")

    def test_batch_c_cid_for_takes_the_buttons_and_leaves_the_reads_and_the_waiting_steps(self) -> None:
        board = mock.Mock()
        board.hub = object()
        acts = boardacts.Acts(board)
        for path, body in (("/api/compact", {}), ("/api/resume", {}), ("/api/title", {}), ("/api/bgstop", {}), ("/api/setting", {}), ("/api/chatconfig", {}), ("/api/tell", {}), ("/api/void", {}), ("/api/hook-ack", {}),
                           ("/api/autorun/stop", {}), ("/api/skill", {"step": "act"}), ("/api/setup", {"step": "save"}), ("/api/integrity", {"step": "accept"}),
                           ("/api/fileop", {"op": "write"}), ("/api/fileop", {"op": "rename"}), ("/api/run", {"op": "stop"}), ("/api/making", {"op": "dismiss"}),
                           ("/api/draft", {"op": "edit"}), ("/api/draft", {"op": "delete"}), ("/api/draft", {"op": "use"}),
                           ("/api/act", {"action": "test runner", "step": "act"}), ("/api/act", {"action": "offwork", "step": "act"}), ("/api/act", {"action": "onwork", "step": "act"})):
            self.assertEqual(acts.cid_for(path, dict(body, cid=CID)), CID, (path, body))
        for path, body in (("/api/autorun/on", {"step": "preview"}), ("/api/autorun/on", {"step": "act"}), ("/api/autorun/on", {}), ("/api/skill", {"step": "preview"}), ("/api/skill", {"step": "list"}), ("/api/skill", {}), ("/api/setup", {"step": "state"}), ("/api/setup", {"step": "probe"}),
                           ("/api/setup", {}), ("/api/integrity", {"step": "preview"}), ("/api/integrity", {}), ("/api/fileop", {"op": "raw"}), ("/api/fileop", {}), ("/api/run", {"op": "start"}), ("/api/run", {"op": "read"}),
                           ("/api/making", {"op": "other"}), ("/api/draft", {"op": "list"}),
                           ("/api/unqueue", {}), ("/api/undo", {}), ("/api/rewind", {"step": "act"}), ("/api/verdict", {}), ("/api/export", {}), ("/api/inbox", {}), ("/api/intake", {"action": "upload"}),
                           ("/api/language", {}), ("/api/connections", {"step": "save"}), ("/api/machine", {"step": "update"}), ("/api/company", {"op": "sync"}), ("/api/gh", {"do": "logout"}), ("/api/host", {"do": "restart"}),
                           ("/api/reboard", {}), ("/api/shutdown", {}), ("/api/pair", {}), ("/api/term", {}), ("/api/kb", {"op": "forget"}), ("/api/super/recharge", {})):
            self.assertEqual(acts.cid_for(path, dict(body, cid=CID)), "", (path, body))  # a read, a preview, or an answer the page cannot go on without

    def test_calls_that_name_no_task_do_not_wait_for_a_task_or_for_each_other(self) -> None:
        board = mock.Mock()
        acts = boardacts.Acts(board)
        gate, ran = threading.Event(), []
        slow = lambda: (gate.wait(5), (200, {"result": None}, [], False))[1]
        quick = lambda: (ran.append(1), (200, {"result": None}, [], False))[1]
        self.assertTrue(acts.start("c-%016x" % 1, {"task": ""}, slow, path="/api/act"))  # Off work: no task
        self.assertTrue(acts.start("c-%016x" % 2, {"codes": []}, quick, path="/api/void"))  # another unnamed call
        self.assertTrue(acts.start("c-%016x" % 3, {"task": "some-task"}, quick))  # and a task's call
        self.assertTrue(wait_for(lambda: len(ran) == 2), ran)  # both ran while the first one still held its place
        gate.set()
        self.assertTrue(acts.start("c-%016x" % 4, {"task": ""}, quick, path="/api/act"))
        self.assertTrue(wait_for(lambda: len(ran) == 3), ran)  # the same unnamed path goes after the first one

    def test_too_many_at_once_is_not_taken_and_the_stamps_are_bounded(self) -> None:
        board = mock.Mock()
        acts = boardacts.Acts(board)
        gate = threading.Event()
        work = lambda: (gate.wait(5), (200, {"result": None}, [], False))[1]
        taken = [acts.start("c-%016x" % n, {"task": "t%d" % n}, work) for n in range(boardacts.RUNNING_MAX + 3)]
        self.assertEqual(taken.count(True), boardacts.RUNNING_MAX)
        self.assertEqual(taken[-3:], [False, False, False])
        gate.set()
        for n in range(boardacts.STAMPED_TASKS + 20):
            acts.stamp(["task%d" % n], "c-%016x" % n)
        self.assertEqual(len(acts.stamps), boardacts.STAMPED_TASKS)
        for n in range(30):
            acts.stamp(["one"], "c-%016x" % n)
        self.assertEqual(len(acts.cids_of("one")), boardacts.STAMPS)

    def test_a_crash_in_the_work_is_a_failure_event(self) -> None:
        board = mock.Mock()
        seen: List[Dict[str, Any]] = []
        board.hub.announce = seen.append
        acts = boardacts.Acts(board)

        def boom() -> Any:
            raise RuntimeError("it broke")

        acts.start(CID, {"task": "t"}, boom)
        self.assertTrue(wait_for(lambda: len(seen) >= 2))
        self.assertEqual((seen[0]["state"], seen[0]["cid"], seen[0]["by"]), ("accepted", CID, "page"))  # taken first
        self.assertEqual((seen[1]["state"], seen[1]["cid"], seen[1]["why"]), ("failed", CID, "it broke"))
        self.assertEqual(acts.running, 0)


class AnnounceTests(unittest.TestCase):
    def hub(self) -> statehub.Hub:
        self.now = [1000.0]
        self.value = [1]
        hub = statehub.Hub(lambda: {"rows": [{"name": "a", "x": self.value[0]}]}, clock=lambda: self.now[0])
        hub.step()
        return hub

    def build(self, hub: statehub.Hub) -> None:
        self.value[0] += 1
        hub.touch("a")
        self.now[0] += 10.0  # past the coalescing and the gap
        hub.step()

    def test_an_acts_line_takes_the_next_number_and_a_later_rows_event_the_one_after(self) -> None:
        hub = self.hub()
        before = hub.current()["seq"]
        number = hub.announce({"cid": CID, "state": "done", "result": {"a": 1}})
        self.assertEqual(number, before + 1)
        self.assertEqual(hub.current()["seq"], before + 1)
        events = hub.since(before, hub.epoch)
        self.assertEqual([(event["topic"], event["seq"], event["cid"], event["t"]) for event in events], [("acts", before + 1, CID, "ev")])
        self.build(hub)
        later = hub.since(before, hub.epoch)
        self.assertEqual([(event["topic"], event["seq"]) for event in later], [("acts", before + 1), ("rows", before + 2)])

    def test_two_writers_never_share_a_number(self) -> None:
        hub = self.hub()
        start = hub.current()["seq"]
        numbers: List[int] = []

        def talk() -> None:
            for n in range(40):
                numbers.append(hub.announce({"cid": "c-%016x" % n, "state": "done"}))

        threads = [threading.Thread(target=talk) for _ in range(4)]
        for thread in threads:
            thread.start()
        for _n in range(10):
            self.build(hub)
        for thread in threads:
            thread.join()
        events = hub.since(start, hub.epoch)
        seqs = [event["seq"] for event in events]
        self.assertEqual(seqs, list(range(start + 1, start + 1 + len(seqs))))
        self.assertEqual(len(set(numbers)), 160)


if __name__ == "__main__":
    unittest.main()
