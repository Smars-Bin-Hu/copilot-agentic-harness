"""1.9.x, delivery 3a: calls with a `cid` are answered "accepted" at once and their outcome comes as an `acts` event (`boardacts`, `statehub.Hub.announce`)."""

from __future__ import annotations

import http.client
import json
import threading
import time
import unittest
from typing import Any, Dict, List
from unittest import mock

from taskcase import TASK
from test_boardserve import ServeCase
from test_boardstream import FakeHub, HubCase

from core import config
from modules.task import boardacts, boardserve, statehub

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

    def post(self, path: str, body: Dict[str, Any]) -> Any:
        return self.request("POST", path, body, cookie=self.pair())

    def outcome(self, cid: str = CID) -> Dict[str, Any]:
        self.assertTrue(wait_for(lambda: any(line.get("cid") == cid for line in self.told)), self.told)
        return [line for line in self.told if line.get("cid") == cid][-1]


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

    def test_the_same_cid_twice_is_worked_out_once(self) -> None:
        body = {"task": TASK, "op": "add", "text": "once", "cid": CID}
        first = self.post("/api/draft", body)[1]
        second = self.post("/api/draft", body)[1]
        self.assertEqual((first.get("accepted"), second.get("accepted")), (True, True))
        self.outcome()
        time.sleep(0.2)
        self.assertEqual(len([line for line in self.told if line.get("cid") == CID]), 1)
        self.assertEqual(len(self.post("/api/draft", {"task": TASK, "op": "list"})[1]["result"]["items"]), 1)

    def test_an_unpaired_browser_is_refused_the_old_way(self) -> None:
        status, data, _ = self.request("POST", "/api/draft", {"task": TASK, "op": "add", "text": "x", "cid": CID})
        self.assertEqual(status, 403)
        self.assertTrue(data.get("unpaired"))
        self.assertEqual(self.told, [])

    def board_acts(self) -> Any:
        return self.boards[0].acts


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
        acts = [line for line in seen if line.get("topic") == "acts"]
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
        line = self.lines(response, lambda one: one.get("topic") == "acts")[-1]
        self.assertEqual((line["state"], line["cid"], line["seq"]), ("failed", CID, hello["seq"] + 1))
        self.assertEqual(line["why"], self.request("POST", "/api/act", body, cookie=cookie)[1]["error"])


class ClassicTests(ServeCase):
    def test_with_no_hub_a_cid_changes_nothing(self) -> None:
        cookie = self.pair()
        status, data, _ = self.request("POST", "/api/draft", {"task": TASK, "op": "add", "text": "x", "cid": CID}, cookie=cookie)
        self.assertEqual(status, 200)
        self.assertNotIn("accepted", data)
        self.assertEqual(data["result"]["saved"], True)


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
        self.assertTrue(wait_for(lambda: seen))
        self.assertEqual((seen[0]["state"], seen[0]["cid"], seen[0]["why"]), ("failed", CID, "it broke"))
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
