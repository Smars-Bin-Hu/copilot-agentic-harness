"""1.9.x: the side topics of the change stream, `super` and `live:<name>` (`boardtopics`): what they send, when, and how little work they make. A fake board and clock for the units;
the real server with a small fake hub for the stream."""

from __future__ import annotations

import copy
import json
import time
import types
import unittest
from typing import Any, Dict, List
from unittest import mock

from test_boardstream import HubCase

from modules.task import boardstream, boardtopics


def merge(held: Any, delta: Dict[str, Any]) -> Dict[str, Any]:
    """What the page does with a talk delta (store.js `mergeTalk`)."""
    out = dict(held or {})
    for key, value in delta.items():
        if isinstance(value, dict) and isinstance(value.get("ids"), list):
            had = {json.dumps(item["id"]): item for item in out.get(key) or []}
            had.update({json.dumps(item["id"]): item for item in value["put"]})
            out[key] = [had[json.dumps(one)] for one in value["ids"]]
        else:
            out[key] = value
    return out


class TalkDeltaTests(unittest.TestCase):
    TALK = {"state": "idle", "spent": 1.0, "limit": 5, "messages": [{"id": 1, "text": "a"}, {"id": 2, "text": "b"}], "asks": [], "says": [{"id": "s1", "text": "x"}]}

    def test_the_first_delta_is_all_of_it_and_the_same_talk_is_nothing(self) -> None:
        first = boardtopics.talk_delta(None, self.TALK)
        self.assertEqual(merge(None, first), self.TALK)
        self.assertEqual(first["messages"], {"ids": [1, 2], "put": self.TALK["messages"]})
        self.assertEqual(boardtopics.talk_delta(copy.deepcopy(self.TALK), self.TALK), {})

    def test_only_the_changed_entries_and_scalars_go(self) -> None:
        newer = copy.deepcopy(self.TALK)
        newer["messages"][1]["text"] = "b grew"
        newer["messages"].append({"id": 3, "text": "c"})
        newer["spent"] = 1.5
        delta = boardtopics.talk_delta(self.TALK, newer)
        self.assertEqual(delta, {"spent": 1.5, "messages": {"ids": [1, 2, 3], "put": [{"id": 2, "text": "b grew"}, {"id": 3, "text": "c"}]}})
        self.assertEqual(merge(self.TALK, delta), newer)
        gone = copy.deepcopy(newer)
        del gone["messages"][0]
        self.assertEqual(merge(newer, boardtopics.talk_delta(newer, gone)), gone)

    def test_entries_without_a_unique_id_go_whole(self) -> None:
        odd = dict(self.TALK, says=[{"text": "no id"}, {"text": "x"}])
        self.assertEqual(boardtopics.talk_delta(self.TALK, odd)["says"], odd["says"])
        twice = dict(self.TALK, asks=[{"id": 1}, {"id": 1}])
        self.assertEqual(boardtopics.talk_delta(self.TALK, twice)["asks"], twice["asks"])


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def fake_board() -> Any:
    board = types.SimpleNamespace()
    board.hub = types.SimpleNamespace(seq=1)
    board.hub.current = lambda: {"seq": board.hub.seq, "rows": {"alpha": {"name": "alpha", "task": "tasks/alpha"}}}
    board.pulse = "p1"
    board.link = types.SimpleNamespace(pulse=lambda: board.pulse, answers=[], asked=[])

    def live(key: str, rev: str, have: int) -> Dict[str, Any]:
        board.link.asked.append((key, rev, have))
        found = board.link.answers[-1] if board.link.answers else {"rev": "x"}
        return {"rev": rev, "same": True} if found["rev"] == rev else found

    board.link.live = live
    board.queue = {"status": {"as_of": "t0", "oldest_s": 5}, "items": [{"id": "a", "waited_s": 5}]}
    board.talk = {"state": "idle", "messages": [{"id": 1, "text": "hi"}]}
    board.brain = types.SimpleNamespace(talk=lambda: board.talk)
    return board


class SideTests(unittest.TestCase):
    def setUp(self) -> None:
        self.board, self.clock = fake_board(), Clock()
        self.works = 0

        def view(board: Any) -> Dict[str, Any]:
            self.works += 1
            return copy.deepcopy(board.queue)

        patch = mock.patch.object(boardtopics, "super_view", view)
        patch.start()
        self.addCleanup(patch.stop)
        self.side = boardtopics.Side(self.board, self.clock)

    def test_readers_share_one_work_and_nothing_is_worked_again_while_nothing_moved(self) -> None:
        first = self.side.current()
        self.assertEqual((first[0], first[1]), (1, 1))
        for _ in range(5):
            self.assertEqual(self.side.current()[:2], (1, 1))
        self.assertEqual(self.works, 1)
        self.clock.now += boardtopics.VIEW_EVERY + 0.1  # the safety net: files of a task folder change with no row changing
        self.assertEqual(self.side.current()[:2], (1, 1))
        self.assertEqual(self.works, 2)

    def test_a_move_of_the_hub_or_the_pulse_works_it_again_after_the_least_gap_and_a_change_counts(self) -> None:
        self.side.current()
        self.board.hub.seq = 2
        self.board.queue = {"status": {"as_of": "t1"}, "items": [{"id": "a"}, {"id": "b"}]}
        self.clock.now += 0.05
        self.assertEqual(self.side.current()[0], 1)  # too soon: the move is kept for the next look
        self.clock.now += boardtopics.MIN_GAP
        self.assertEqual(self.side.current()[0], 2)
        self.board.pulse = "p2"
        self.board.talk = {"state": "thinking", "messages": [{"id": 1, "text": "hi"}, {"id": 2, "text": "..."}]}
        self.clock.now += boardtopics.MIN_GAP
        vrev, trev, _view, talk = self.side.current()
        self.assertEqual((vrev, trev), (2, 2))  # the queue is the same, the talk is not
        self.assertEqual(len(talk["messages"]), 2)

    def test_time_fields_alone_make_a_new_number_only_every_so_often(self) -> None:
        self.side.current()
        for waited in (6, 7, 8):
            self.board.queue = {"status": {"as_of": "t%d" % waited, "oldest_s": waited}, "items": [{"id": "a", "waited_s": waited}]}
            self.clock.now += boardtopics.VIEW_EVERY + 0.1
            self.assertEqual(self.side.current()[0], 1 if self.clock.now - 1000.0 < boardtopics.TIME_EVERY else 2, waited)
        self.clock.now += boardtopics.TIME_EVERY
        self.board.queue = {"status": {"as_of": "t9", "oldest_s": 40}, "items": [{"id": "a", "waited_s": 40}]}
        self.assertEqual(self.side.current()[0], 2)

    def test_a_work_that_fails_keeps_the_last_answer(self) -> None:
        self.side.current()
        self.board.brain.talk = lambda: (_ for _ in ()).throw(RuntimeError("no"))
        self.board.hub.seq = 3
        self.clock.now += 1
        with mock.patch.object(boardtopics, "trouble") as said:
            vrev, trev, view, talk = self.side.current()
        self.assertEqual((trev, talk["state"]), (1, "idle"))
        said.assert_called_once()


class ConnTests(unittest.TestCase):
    def setUp(self) -> None:
        self.board, self.clock = fake_board(), Clock()
        self.board.side = boardtopics.Side(self.board, self.clock)
        patch = mock.patch.object(boardtopics, "super_view", lambda board: copy.deepcopy(board.queue))
        patch.start()
        self.addCleanup(patch.stop)

    def test_super_says_everything_once_then_only_what_moved(self) -> None:
        conn = boardtopics.Conn(self.board, ["rows", "super"], self.clock)
        first = conn.lines()
        self.assertEqual(len(first), 1)
        self.assertEqual((first[0]["t"], first[0]["topic"], "seq" in first[0]), ("ev", "super", False))
        self.assertEqual(first[0]["queue"], self.board.queue)
        self.assertEqual(merge(None, first[0]["talk"]), self.board.talk)
        self.assertEqual(conn.lines(), [])
        self.board.talk = {"state": "thinking", "messages": [{"id": 1, "text": "hi"}, {"id": 2, "text": "ok"}]}
        self.board.pulse = "p2"
        self.clock.now += 1
        later = conn.lines()
        self.assertEqual(len(later), 1)
        self.assertNotIn("queue", later[0])
        self.assertEqual(later[0]["talk"]["messages"]["put"], [{"id": 2, "text": "ok"}])
        self.assertEqual(merge(merge(None, first[0]["talk"]), later[0]["talk"]), self.board.talk)

    def test_a_reader_that_did_not_ask_gets_nothing_and_a_late_reader_gets_the_whole_of_it(self) -> None:
        self.assertEqual(boardtopics.Conn(self.board, ["rows"], self.clock).lines(), [])
        one = boardtopics.Conn(self.board, ["super"], self.clock)
        one.lines()
        late = boardtopics.Conn(self.board, ["super"], self.clock)
        self.assertEqual(late.lines()[0]["queue"], self.board.queue)

    def test_live_is_whole_at_first_then_asked_with_what_the_reader_has(self) -> None:
        self.board.link.answers.append({"rev": "r1", "n": 4, "items": [{"id": "i"}]})
        conn = boardtopics.Conn(self.board, ["live:alpha"], self.clock)
        self.assertTrue(conn.fast())
        first = conn.lines()
        self.assertEqual(first, [{"t": "ev", "topic": "live:alpha", "live": {"rev": "r1", "n": 4, "items": [{"id": "i"}]}}])
        self.assertEqual(self.board.link.asked[0], ("tasks/alpha", "", -1))  # the key the link holds the chat under: the row's task
        self.board.link.answers.append({"rev": "r2", "n": 5, "items": []})
        self.assertEqual(conn.lines(), [])  # not twice inside the least gap
        self.assertEqual(len(self.board.link.asked), 1)
        self.clock.now += boardtopics.LIVE_GAP
        self.assertEqual(conn.lines()[0]["live"]["rev"], "r2")
        self.assertEqual(self.board.link.asked[-1], ("tasks/alpha", "r1", 4))  # what the reader had
        self.clock.now += boardtopics.LIVE_GAP
        self.assertEqual(conn.lines(), [])
        self.assertEqual(self.board.link.asked[-1], ("tasks/alpha", "r2", 5))

    def test_a_live_answer_without_a_number_asks_for_everything_next_time(self) -> None:
        self.board.link.answers.append({"rev": "r1", "bound": False, "why": "no-chat"})
        conn = boardtopics.Conn(self.board, ["live:beta"], self.clock)
        self.assertEqual(len(conn.lines()), 1)
        self.assertEqual(self.board.link.asked[0][0], "beta")  # the hub does not hold it: the name stands
        self.clock.now += 1
        self.board.link.answers.append({"rev": "r2", "bound": False, "why": "other"})
        conn.lines()
        self.assertEqual(self.board.link.asked[-1], ("beta", "r1", -1))

    def test_a_fault_in_one_topic_does_not_stop_the_others(self) -> None:
        self.board.link.live = lambda *args: (_ for _ in ()).throw(RuntimeError("x"))
        conn = boardtopics.Conn(self.board, ["super", "live:alpha"], self.clock)
        with mock.patch.object(boardtopics, "trouble") as said:
            lines = conn.lines()
        self.assertEqual([line["topic"] for line in lines], ["super"])
        said.assert_called_once()


class TaskTopicTests(unittest.TestCase):
    """`task:<name>`: a line when the hub's mark, the row's version, the stream file or the chat link of the task moved; nothing otherwise."""

    def setUp(self) -> None:
        import tempfile
        from pathlib import Path

        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.board, self.clock = fake_board(), Clock()
        self.board.root = Path(self.dir.name)
        self.board.marks = {"alpha": 1}
        self.board.row = {"name": "alpha", "task": "tasks/alpha", "v": 3}
        self.board.hub = types.SimpleNamespace(epoch="e1", mark=lambda name: self.board.marks.get(name, 0) + (self.board.marks.get("", 0) if name else 0), peek=lambda: {"rows": {"alpha": self.board.row}})
        self.board.link_state = {"chat": "idle"}
        self.board.part_link_view = lambda task, name: self.board.link_state
        self.conn = boardtopics.Conn(self.board, ["rows", "task:alpha"], self.clock)

    def test_it_says_once_at_subscribe_and_then_nothing_while_nothing_moves(self) -> None:
        self.assertTrue(self.conn.wants())
        self.assertTrue(self.conn.slow() and not self.conn.fast())
        first = self.conn.lines()
        self.assertEqual(len(first), 1)
        self.assertEqual((first[0]["t"], first[0]["topic"], "seq" in first[0]), ("ev", "task:alpha", False))
        self.assertEqual((first[0]["epoch"], first[0]["mark"], first[0]["v"]), ("e1", 1, 3))
        self.assertEqual(first[0]["any"], 0)
        for _ in range(5):
            self.clock.now += 1
            self.assertEqual(self.conn.lines(), [])

    def test_each_thing_that_moves_makes_a_line_and_only_that(self) -> None:
        self.conn.lines()
        self.clock.now += 1
        self.board.marks["alpha"] = 2
        self.assertEqual(self.conn.lines()[0]["mark"], 2)
        self.clock.now += 1
        self.board.row = dict(self.board.row, v=4)
        self.assertEqual(self.conn.lines()[0]["v"], 4)
        self.clock.now += 1
        self.board.link_state = {"chat": "busy"}
        self.assertEqual(len(self.conn.lines()), 1)
        self.clock.now += 1
        self.board.marks["other"] = 9  # another task: not this reader's line
        self.assertEqual(self.conn.lines(), [])
        self.clock.now += 1
        self.board.marks[""] = 1  # a change nobody could name: in the mark of every task, and said apart
        found = self.conn.lines()
        self.assertEqual((len(found), found[0]["any"], found[0]["mark"]), (1, 1, 3))

    def test_the_stream_file_is_one_stat_and_its_change_is_a_line(self) -> None:
        from modules.task import taskparts

        path = self.board.root / "stream.jsonl"
        with mock.patch.object(taskparts.chatstream, "stream_file", lambda root, task: path):
            first = self.conn.lines()[0]
            self.assertEqual(first["stream"], [0, -1])  # the file is not there: a value of its own
            path.write_text("{}\n", encoding="utf-8")
            self.clock.now += 1
            found = self.conn.lines()
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0]["stream"][1], 3)
            self.clock.now += 1
            self.assertEqual(self.conn.lines(), [])

    def test_it_is_looked_at_no_more_often_than_the_gap(self) -> None:
        self.conn.lines()
        self.board.marks["alpha"] = 2
        self.clock.now += boardtopics.TASK_GAP / 2
        self.assertEqual(self.conn.lines(), [])
        self.clock.now += boardtopics.TASK_GAP
        self.assertEqual(len(self.conn.lines()), 1)

    def test_a_task_the_hub_does_not_hold_still_answers_and_a_fault_stops_nothing(self) -> None:
        other = boardtopics.Conn(self.board, ["task:ghost", "super"], self.clock)
        self.board.side = boardtopics.Side(self.board, self.clock)
        found = [line for line in other.lines() if line["topic"] == "task:ghost"]
        self.assertEqual((found[0]["v"], found[0]["stream"]), (None, None))
        self.board.part_link_view = lambda task, name: (_ for _ in ()).throw(RuntimeError("x"))
        self.clock.now += 1
        with mock.patch.object(boardtopics, "trouble") as said:
            self.assertEqual(self.conn.lines(), [])
        said.assert_called_once()

    def test_a_classic_board_follows_no_task(self) -> None:
        board = types.SimpleNamespace(hub=None, link=object())
        conn = boardtopics.Conn(board, ["task:a"])
        self.assertEqual((conn.tasks, conn.wants(), conn.lines()), ({}, False, []))


class WantedTests(unittest.TestCase):
    def test_the_side_topics_are_known_once_and_in_order_and_a_bad_name_is_left_out(self) -> None:
        got = boardstream.wanted({"topics": ["rows", "super", "super", "live:ok-1", "live:", "live:../x", "live:.hid", "live:a/b", "other", 5, "acts", "live:ok-1"]})
        self.assertEqual(got, ["rows", "super", "live:ok-1", "acts"])

    def test_task_topics_are_known_with_a_good_name_and_at_most_a_few(self) -> None:
        got = boardstream.wanted({"topics": ["task:ok-1", "task:", "task:../x", "task:.hid", "task:a/b", "task:ok-1"] + ["task:t%d" % number for number in range(9)]})
        self.assertEqual(got[0], "task:ok-1")
        self.assertEqual(len(got), boardtopics.MAX_TASK)

    def test_the_most_live_topics_one_reader_may_have(self) -> None:
        got = boardstream.wanted({"topics": ["live:t%d" % number for number in range(30)]})
        self.assertEqual(len(got), boardtopics.MAX_LIVE)
        self.assertEqual(len(boardtopics.Conn(types.SimpleNamespace(link=object()), got).live), boardtopics.MAX_LIVE)


class StreamTopicTests(HubCase):
    def read(self, response: Any, count: int) -> List[Dict[str, Any]]:
        return [self.line(response) for _ in range(count)]

    def test_super_comes_after_hello_with_the_queue_and_the_talk_and_follows_the_hub(self) -> None:
        _connection, response = self.open_stream({"topics": ["rows", "super"], "since": 0})
        hello = self.line(response)
        self.assertEqual(hello["t"], "hello")
        first = self.line(response)
        self.assertEqual((first["t"], first["topic"], "seq" in first), ("ev", "super", False))
        self.assertIn("items", first["queue"])
        self.assertIn("mates", first["queue"])
        self.assertIn("state", first["talk"])
        self.assertEqual(len(first["queue"]["items"]), 1)  # the task waits (the agent stopped)
        self.agent_at_work()  # ... and now the agent works: the rows change, the hub says so
        self.hub.emit("beta")  # the List's event, then the queue worked out from the rows of that very round
        event = self.line(response)
        self.assertEqual((event["topic"], event["seq"]), ("rows", 2))
        again = self.line(response)
        self.assertEqual(again["topic"], "super")
        self.assertNotIn("talk", again)  # the talk did not change
        self.assertEqual(again["queue"]["items"], [])
        self.assertEqual(again["queue"]["items"], self.board_view()["items"])  # the endpoint says the same

    def board_view(self) -> Dict[str, Any]:
        status, data, _headers = self.request("POST", "/api/super", {})
        self.assertEqual(status, 200)
        return data

    def test_a_reader_that_asked_for_rows_only_is_told_nothing_else(self) -> None:
        _connection, response = self.open_stream()
        self.assertEqual(self.line(response)["t"], "hello")
        self.hub.emit("beta")
        self.assertEqual(self.line(response)["topic"], "rows")
        self.assertEqual(self.line(response)["t"], "beat")  # next is the beat, not a queue

    def test_a_live_topic_gives_the_answer_the_poll_gives(self) -> None:
        _connection, response = self.open_stream({"topics": ["rows", "live:alpha"], "since": 0})
        self.assertEqual(self.line(response)["t"], "hello")
        found = self.line(response)
        self.assertEqual((found["topic"], "seq" in found), ("live:alpha", False))
        answer = self.request("POST", "/api/live", {"task": "alpha"})[1]["live"]
        self.assertEqual(found["live"], answer)
        self.assertEqual(self.line(response)["t"], "beat")  # nothing changed: nothing more

    def test_a_task_topic_says_where_the_task_stands_once_and_again_when_the_hub_marks_it(self) -> None:
        marks = {"alpha": 0}  # the fake hub keeps no marks (other tests rely on that: no memo): this test gives it some
        self.hub.mark = lambda name: marks.get(name, 0)
        _connection, response = self.open_stream({"topics": ["rows", "task:alpha"], "since": 0})
        self.assertEqual(self.line(response)["t"], "hello")
        first = self.line(response)
        self.assertEqual((first["topic"], "seq" in first, first["mark"], first["v"]), ("task:alpha", False, 0, 1))
        self.assertEqual(self.line(response)["t"], "beat")  # nothing moved: nothing more
        marks["alpha"] += 1
        found = self.line(response)
        self.assertEqual((found["topic"], found["mark"]), ("task:alpha", 1))

    def test_nothing_is_looked_at_for_a_topic_nobody_asked_for(self) -> None:
        with mock.patch.object(boardtopics.Conn, "_live") as live, mock.patch.object(boardtopics.Conn, "_super") as queue:
            _connection, response = self.open_stream()
            self.line(response)
            time.sleep(0.3)
        live.assert_not_called()
        queue.assert_not_called()


class ClassicTopicTests(unittest.TestCase):
    def test_the_classic_board_has_no_side_and_a_connection_asks_for_nothing(self) -> None:
        board = types.SimpleNamespace(hub=None, link=object())
        conn = boardtopics.Conn(board, ["super", "live:a"])
        self.assertFalse(conn.super)
        self.assertEqual(conn.lines()[:0], [])


if __name__ == "__main__":
    unittest.main()
