"""1.9.x: the change stream of the board (`/api/stream`, `/api/state`, `/api/notice`) with a small fake state hub, and the switch `board.core`."""

from __future__ import annotations

import http.client
import datetime
import json
import os
import re
import tempfile
import threading
import time
import types
from pathlib import Path
from typing import Any, Dict, List, Optional
import unittest
from unittest import mock

from taskcase import NAME, TASK
from test_boardserve import ServeCase

from core import approvals, config, meter, notify, skillpins, tasks
from core.logs import session_log_path
from core.state import state_path as session_state_path
from modules.task import boardserve, boardstream, statehub, task as task_ops


class FakeHub:
    """The methods of `statehub.Hub` (section 11.1 of the design), with events made by the test."""

    def __init__(self, build: Any, watch: Any = None) -> None:
        self.build, self.watch = build, watch
        self.epoch, self.seq = "e1", 1
        self.events: List[Dict[str, Any]] = []
        self.rows: Dict[str, Any] = {"alpha": {"name": "alpha", "v": 1}}
        self.touched: List[Any] = []
        self.answered: List[int] = []  # the seq of each answer
        self.drift = False  # an event is published right after each answer
        self.started = self.stopped = False
        self.changed = threading.Condition()

    def builds(self) -> int:
        return 1

    def compare(self) -> List[Dict[str, str]]:
        return list(getattr(self, "differs", []))

    def start(self) -> None:
        self.started = True

    def stop(self) -> None:
        self.stopped = True

    def touch(self, task: str = "", part: str = "state") -> None:
        self.touched.append((task, part))

    def current(self) -> Dict[str, Any]:
        return {"epoch": self.epoch, "seq": self.seq, "rows": self.rows, "order": list(self.rows), "extra": {"hidden": 2, "making": []}, "built_at": 0.0}

    def answer(self) -> Dict[str, Any]:
        out = {**self.build(), "epoch": self.epoch, "seq": self.seq}  # the numbers of the snapshot the rows come from
        self.answered.append(self.seq)
        if self.drift:
            self.emit("drift")
        return out

    def since(self, seq: int, epoch: str) -> Optional[list]:
        if epoch != self.epoch:
            return None
        return [event for event in self.events if event["seq"] > seq]

    def wait(self, seq: int, timeout: float) -> bool:
        with self.changed:
            return self.changed.wait_for(lambda: self.seq > seq, timeout)

    def emit(self, name: str = "beta") -> None:
        with self.changed:
            self.seq += 1
            self.events.append({"t": "ev", "seq": self.seq, "topic": "rows", "put": {name: {"name": name, "v": 1}}})
            self.changed.notify_all()


class HubCase(ServeCase):
    core = "hub"
    rate = 0

    def make_link(self) -> Any:
        """Called while the server is made: the setting and the hub are put in place first."""
        override = config.override_path(self.root, "task")
        override.parent.mkdir(parents=True, exist_ok=True)
        override.write_text(json.dumps({"board": {"core": self.core}}), encoding="utf-8")
        made: List[FakeHub] = []
        self.fakes = made

        def new(build: Any, watch: Any, marks: Any = None) -> FakeHub:
            made.append(FakeHub(build, watch))
            return made[0]

        patches = [mock.patch.object(boardserve, "new_hub", new), mock.patch.object(boardserve, "listen_notices", lambda fn: None),
                   mock.patch.object(boardstream, "BEAT", 0.3), mock.patch.object(boardstream, "SLICE", 0.05)]
        if self.rate:
            patches.append(mock.patch.object(boardstream, "NOTICES_PER_SECOND", self.rate))
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        return None

    def pair(self) -> str:
        """A pairing code works once: the cookie is kept for the test."""
        if not getattr(self, "cookie", ""):
            self.cookie = super().pair()
        return self.cookie

    @property
    def hub(self) -> FakeHub:
        return self.fakes[0]

    def open_stream(self, body: Optional[Dict[str, Any]] = None) -> Any:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        connection.request("POST", "/api/stream", body=json.dumps(body or {"topics": ["rows"], "since": 0}), headers={"Host": f"127.0.0.1:{self.port}", boardserve.HEADER: "1", "Cookie": self.pair()})
        response = connection.getresponse()
        self.addCleanup(connection.close)
        return connection, response

    def line(self, response: Any) -> Dict[str, Any]:
        return json.loads(response.readline().decode("utf-8"))

    def serving(self) -> int:
        """The threads that answer a request (the server starts one for each connection; the name of a thread differs between Pythons, its target does not)."""
        return sum(1 for thread in threading.enumerate() if getattr(getattr(thread, "_target", None), "__name__", "") == "process_request_thread")

    def notice(self, body: Dict[str, Any], header: bool = True) -> Dict[str, Any]:
        return self.request("POST", "/api/notice", body, header=header)[1]


class StreamTests(HubCase):
    def test_hello_has_the_snapshot_then_an_event_then_a_beat(self) -> None:
        _connection, response = self.open_stream()
        self.assertEqual(response.getheader("Content-Type").split(";")[0], "application/x-ndjson")
        hello = self.line(response)
        self.assertEqual((hello["t"], hello["epoch"], hello["seq"]), ("hello", "e1", 1))
        self.assertEqual(hello["snap"]["rows"], self.hub.rows)
        self.assertEqual((hello["snap"]["order"], hello["snap"]["hidden"]), (["alpha"], 2))
        self.hub.emit("beta")
        event = self.line(response)
        self.assertEqual((event["t"], event["seq"], event["topic"]), ("ev", 2, "rows"))
        self.assertIn("beta", event["put"])
        started = time.monotonic()
        beat = self.line(response)
        self.assertEqual((beat["t"], beat["seq"]), ("beat", 2))
        self.assertGreaterEqual(time.monotonic() - started, 0.2)

    def test_a_page_that_missed_nothing_gets_no_snapshot(self) -> None:
        self.hub.emit("beta")
        _connection, response = self.open_stream({"topics": ["rows"], "since": 1, "epoch": "e1"})
        hello = self.line(response)
        self.assertEqual((hello["t"], hello["seq"], "snap" in hello), ("hello", 1, False))
        self.assertEqual(self.line(response)["seq"], 2)

    def test_another_epoch_gets_a_snapshot(self) -> None:
        _connection, response = self.open_stream({"topics": ["rows"], "since": 5, "epoch": "other"})
        hello = self.line(response)
        self.assertEqual((hello["epoch"], hello["seq"]), ("e1", 1))
        self.assertIn("snap", hello)

    def test_a_slow_reader_is_given_resync(self) -> None:
        cut = []
        with mock.patch.object(self.hub, "since", lambda seq, epoch: None if cut else []):
            _connection, response = self.open_stream()
            self.assertEqual(self.line(response)["t"], "hello")
            cut.append(1)  # the hub no longer holds what this reader missed
            self.assertEqual(self.line(response), {"t": "resync"})
            self.assertEqual(response.readline(), b"")  # and the connection is closed

    def test_closing_the_client_ends_the_thread_of_the_stream(self) -> None:
        before = self.serving()
        connection, response = self.open_stream()
        self.line(response)
        deadline = time.time() + 5
        while self.serving() <= before and time.time() < deadline:
            time.sleep(0.02)
        self.assertGreater(self.serving(), before)
        response.close()
        connection.close()
        deadline = time.time() + 5
        while self.serving() > before and time.time() < deadline:
            time.sleep(0.02)
        self.assertEqual(self.serving(), before)


class StateTests(HubCase):
    def state(self, body: Dict[str, Any]) -> Dict[str, Any]:
        return self.request("POST", "/api/state", body, cookie=self.pair())[1]

    def test_it_answers_at_once_when_behind_and_holds_when_not(self) -> None:
        self.hub.emit("beta")
        started = time.monotonic()
        data = self.state({"topics": ["rows"], "since": 1, "epoch": "e1", "wait": 5})
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertEqual((data["seq"], [event["seq"] for event in data["events"]]), (2, [2]))
        started = time.monotonic()
        data = self.state({"topics": ["rows"], "since": 2, "epoch": "e1", "wait": 0.4})
        self.assertGreaterEqual(time.monotonic() - started, 0.3)
        self.assertEqual((data["seq"], data["events"]), (2, []))

    def test_a_new_event_ends_the_hold(self) -> None:
        threading.Timer(0.2, self.hub.emit).start()
        started = time.monotonic()
        data = self.state({"topics": ["rows"], "since": 1, "epoch": "e1", "wait": 5})
        self.assertLess(time.monotonic() - started, 3.0)
        self.assertEqual(len(data["events"]), 1)

    def test_another_epoch_gets_a_snapshot(self) -> None:
        data = self.state({"topics": ["rows"], "since": 1, "epoch": "old"})
        self.assertEqual((data["epoch"], data["seq"], data["snap"]["order"]), ("e1", 1, ["alpha"]))
        self.assertNotIn("events", data)


class MeterTests(HubCase):
    """1.9.x: what the stream paths and the page's own report put into the board's meter."""

    def setUp(self) -> None:
        super().setUp()
        deadline = time.time() + 10
        while not meter.enabled() and time.time() < deadline:
            time.sleep(0.02)
        self.assertTrue(meter.enabled())

    def rows(self) -> Dict[str, Any]:
        return {row["name"]: row for row in meter.snapshot()["rows"]}

    def count(self, name: str) -> int:
        return self.rows().get(name, {"n": 0})["n"]

    def look(self, body: Dict[str, Any]) -> Any:
        return self.request("POST", "/api/look", body, cookie=self.pair())

    def test_open_and_poll_are_counted_and_an_event_line_has_the_time_it_was_sent(self) -> None:
        opened, polled = self.count("stream.open"), self.count("stream.poll")
        _connection, response = self.open_stream()
        self.line(response)
        self.hub.emit("beta")
        event = self.line(response)
        self.assertLessEqual(abs(event["ts"] - time.time() * 1000), 5000)
        self.assertEqual(self.count("stream.open"), opened + 1)
        self.request("POST", "/api/state", {"topics": ["rows"], "since": 0, "wait": 0}, cookie=self.pair())
        self.assertEqual(self.count("stream.poll"), polled + 1)

    def test_a_page_report_becomes_rows_and_nothing_else_of_it_is_kept(self) -> None:
        before = self.count("page.longtask"), self.count("page.lag")
        self.assertEqual(self.look({"page": "p1", "visible": True, "pg": {"lt": 3, "ltsum": 400, "ltmax": 250, "lag": 10, "lagsum": 500, "lagmax": 120, "name": "secret-task"}})[1].get("ok"), True)
        rows = self.rows()
        self.assertEqual(rows["page.longtask"]["n"], before[0] + 3)
        self.assertEqual(rows["page.lag"]["n"], before[1] + 10)
        self.assertGreaterEqual(rows["page.longtask"]["max_ms"], 250.0)
        self.assertGreaterEqual(rows["page.lag"]["max_ms"], 120.0)
        self.assertNotIn("secret-task", str(meter.snapshot()))

    def test_a_silly_report_is_clamped_or_ignored(self) -> None:
        before = self.count("page.longtask"), self.count("page.lag")
        for bad in ("x", 5, [1], {"lt": "9", "ltmax": -1, "lag": True, "lagsum": 1e300}, {"lt": float("inf")}, {"lt": 0, "lag": 0}):
            self.assertEqual(self.look({"page": "p2", "visible": True, "pg": bad})[0], 200)
        self.assertEqual((self.count("page.longtask"), self.count("page.lag")), before)
        self.look({"page": "p2", "visible": True, "pg": {"lt": 1e12, "ltsum": 1e300, "ltmax": 1e300}})  # a count over the bound and times over it count as nothing
        self.assertEqual(self.count("page.longtask"), before[0])
        self.look({"page": "p2", "visible": True, "pg": {"lt": 2, "ltsum": 1e9, "ltmax": 1e9}})
        self.assertLessEqual(self.rows()["page.longtask"]["max_ms"], 3.6e6)

    def test_a_report_on_the_stream_and_state_bodies_counts_too(self) -> None:
        before = self.count("page.lag")
        _connection, response = self.open_stream({"topics": ["rows"], "since": 0, "pg": {"lag": 4, "lagsum": 40, "lagmax": 20}})
        self.line(response)
        self.request("POST", "/api/state", {"topics": ["rows"], "since": 0, "wait": 0, "pg": {"lag": 1, "lagsum": 5, "lagmax": 5}}, cookie=self.pair())
        self.assertEqual(self.count("page.lag"), before + 5)


class PairingTests(HubCase):
    def test_stream_and_state_need_the_pairing_and_notice_does_not(self) -> None:
        for path in ("/api/stream", "/api/state"):
            status, data, _headers = self.request("POST", path, {"topics": ["rows"], "since": 0})
            self.assertEqual((status, data.get("unpaired")), (403, True), path)
        self.assertEqual(self.notice({"task": NAME, "part": "state"})["ok"], True)


class NumberTests(HubCase):
    def test_a_number_of_a_body_is_bounded_or_the_default(self) -> None:
        number = boardstream.number
        self.assertEqual((number(5), number(2.5), number(0)), (5.0, 2.5, 0.0))
        for bad in (10 ** 400, -1, float("nan"), float("inf"), "5", True, [3], None, {}):
            self.assertEqual(number(bad, 7.0), 7.0, repr(bad))
        self.assertEqual(boardstream.whole(10 ** 400), 0)

    def test_state_survives_a_silly_wait(self) -> None:
        cookie = self.pair()
        for wait in (10 ** 400, -5, float("1e999"), "x", True, [1]):
            body = '{"topics": ["rows"], "since": 1, "epoch": "e1", "wait": %s}' % (json.dumps(wait) if not isinstance(wait, float) else "1e999")
            connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
            connection.request("POST", "/api/state", body=body, headers={"Host": f"127.0.0.1:{self.port}", boardserve.HEADER: "1", "Cookie": cookie})
            response = connection.getresponse()
            self.assertEqual((response.status, json.loads(response.read())["events"]), (200, []), wait)
            connection.close()


class NoticeOutTests(ServeCase):
    """What a `harness` command's write does to the board, by what its port file says."""

    def command_writes(self) -> int:
        from core import notify
        self.addCleanup(notify.outbound, False)
        notify.outbound(True)  # as the entry point of a command
        with mock.patch("socket.create_connection") as connect:
            notify.changed(self.root, TASK)
        return connect.call_count

    def test_a_board_file_with_no_core_is_a_board_of_an_older_version_and_is_told_nothing(self) -> None:
        self.assertEqual(json.loads((self.root / ".harness" / "runtime" / "board-serve.json").read_text(encoding="utf-8"))["core"], "hub")  # every board of this version says so
        path = self.root / ".harness" / "runtime" / "board-serve.json"
        path.write_text(json.dumps({"port": self.port}), encoding="utf-8")
        self.assertEqual(self.command_writes(), 0)

    def test_the_board_own_process_never_sends(self) -> None:
        from core import notify
        with mock.patch("socket.create_connection") as connect:
            notify.changed(self.root, TASK)
        self.assertEqual(connect.call_count, 0)


class HubNoticeOutTests(HubCase):
    def test_a_hub_board_is_told_once_and_not_by_its_own_process(self) -> None:
        from core import notify
        self.assertEqual(json.loads((self.root / ".harness" / "runtime" / "board-serve.json").read_text(encoding="utf-8"))["core"], "hub")
        with mock.patch("socket.create_connection") as connect:
            notify.changed(self.root, TASK)  # the board's own process: outbound was switched off by `serve`
        self.assertEqual(connect.call_count, 0)
        self.addCleanup(notify.outbound, False)
        notify.outbound(True)  # a command
        with mock.patch("socket.create_connection") as connect:
            notify.changed(self.root, TASK)
        self.assertEqual(connect.call_count, 1)


class NoticeTests(HubCase):
    def test_a_command_changing_a_task_touches_the_hub_over_the_port(self) -> None:
        """End to end: `task.locked` in this process with `outbound`, the port file where notify reads it, the real server, the fake hub."""
        runtime = self.root / ".harness" / "runtime"
        runtime.mkdir(parents=True, exist_ok=True)
        (runtime / "board-serve.json").write_text(json.dumps({"port": self.port, "core": "hub"}), encoding="utf-8")
        self.hub.touched.clear()
        self.addCleanup(notify.outbound, False)
        notify.outbound(True)
        with task_ops.locked(self.root, TASK) as data:
            data["waiting"] = None
        deadline = time.time() + 5
        while (NAME, "state") not in self.hub.touched and time.time() < deadline:
            time.sleep(0.02)
        self.assertIn((NAME, "state"), self.hub.touched)

    def test_it_touches_the_hub_for_a_task_that_exists(self) -> None:
        self.assertEqual(self.notice({"task": NAME, "part": "calls"})["ok"], True)
        self.assertIn((NAME, "calls"), self.hub.touched)

    def test_it_refuses_what_it_should_and_never_echoes(self) -> None:
        before = len(self.hub.touched)
        for body in ({"task": NAME, "part": "everything"}, {"task": "nothing-here", "part": "state"}, {"task": "../" + NAME, "part": "state"}, {"task": f"a/{NAME}", "part": "state"},
                     {"task": "..", "part": "state"}, {"task": 5, "part": "state"}, {"part": "state"}, {"task": NAME * 100, "part": "log"}):
            data = self.notice(body)
            self.assertEqual((data["ok"], sorted(set(data) - {"language"})), (True, ["ok"]), body)  # the same answer whatever it did inside
        self.assertEqual(len(self.hub.touched), before)

    def test_it_needs_the_header_and_no_pairing(self) -> None:
        status, _data, _headers = self.request("POST", "/api/notice", {"task": NAME, "part": "state"}, header=False)
        self.assertEqual(status, 403)
        self.assertNotIn((NAME, "state"), self.hub.touched)
        status, data, _headers = self.request("POST", "/api/notice", {"task": NAME, "part": "state"})  # no cookie
        self.assertEqual((status, data["ok"]), (200, True))


class RateTests(HubCase):
    rate = 3

    def test_what_is_over_the_limit_is_dropped(self) -> None:
        answers = [self.notice({"task": NAME, "part": "state"})["ok"] for _ in range(20)]
        self.assertEqual(answers, [True] * 20)
        touches = len([item for item in self.hub.touched if item == (NAME, "state")])
        self.assertLessEqual(touches, 6)  # 3 a second; the run may cross one second
        self.assertGreater(touches, 0)


class PinBase(HubCase):
    """2.0 (INTERFACE 6b): two skills on disk, a counter on the reads of the pins file, and the calls the tests make."""

    def setUp(self) -> None:
        super().setUp()
        for name in ("demo-one", "demo-two"):
            folder = self.root / ".github" / "skills" / name
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: 'A demo. Use when asked.'\n---\n", encoding="utf-8")
        self.board = self.served_boards[0]
        self.reads = mock.patch.object(skillpins, "read", wraps=skillpins.read)
        self.counter = self.reads.start()
        self.addCleanup(self.reads.stop)

    def skills(self, body: Dict[str, Any], paired: bool = True) -> Any:
        return self.request("POST", "/api/skills", body, cookie=self.pair() if paired else "")

    def topic_lines(self, response: Any, count: int) -> List[Dict[str, Any]]:
        found: List[Dict[str, Any]] = []
        deadline = time.monotonic() + 5
        while len(found) < count and time.monotonic() < deadline:
            line = self.line(response)
            if line.get("topic") == "skillpins":
                found.append(line)
        return found


class SkillPinTests(PinBase):
    """The pins of the `/ Skill` menu are read when the board starts, by a notice and by a click, never otherwise; the topic `skillpins` tells the pages that follow it."""

    def test_the_topic_sends_the_pins_once_when_a_reader_joins_and_again_when_they_change(self) -> None:
        _connection, response = self.open_stream({"topics": ["skillpins"], "since": 0})
        self.assertEqual(self.line(response)["t"], "hello")
        self.assertEqual(self.topic_lines(response, 1), [{"t": "ev", "topic": "skillpins", "pins": []}])
        status, data, _headers = self.skills({"op": "pin", "name": "demo-two", "on": True})
        self.assertEqual((status, data["result"]["view"]["pins"]), (200, ["demo-two"]))
        self.assertEqual(self.topic_lines(response, 1)[0]["pins"], ["demo-two"])
        skillpins.write(self.root, ["demo-two", "demo-one"])  # a hand edit that nobody told the board of: not seen
        beats = 0
        while beats < 2:
            line = self.line(response)
            self.assertNotEqual(line.get("topic"), "skillpins")
            beats += line.get("t") == "beat"
        self.notice({"part": "skills"})
        self.assertEqual(self.topic_lines(response, 1)[0]["pins"], ["demo-two", "demo-one"])

    def test_the_file_is_read_by_nothing_while_pages_are_open_and_idle(self) -> None:
        _connection, response = self.open_stream({"topics": ["rows", "skillpins"], "since": 0})
        self.line(response)
        beats = 0
        while beats < 4:  # a few seconds of an open page: the stream beats and looks
            beats += self.line(response).get("t") == "beat"
        for _ in range(3):
            self.assertEqual(self.skills({"op": "view"})[0], 200)
            self.assertEqual(self.request("POST", "/api/skill", {"step": "menu"}, cookie=self.pair())[0], 200)
        self.assertEqual(self.counter.call_count, 0, "the pins file was read while nothing changed it")
        self.skills({"op": "pin", "name": "demo-one", "on": True})
        self.assertEqual(self.counter.call_count, 1, "a click reads the file it writes over, once")
        self.notice({"part": "skills"})
        self.assertEqual(self.counter.call_count, 2, "a notice reads it once")

    def test_a_click_needs_the_pairing_and_a_notice_does_not_and_tells_nobody_anything(self) -> None:
        status, data, _headers = self.skills({"op": "pin", "name": "demo-one", "on": True}, paired=False)
        self.assertEqual((status, data.get("unpaired")), (403, True))
        self.assertFalse(skillpins.path(self.root).exists())
        skillpins.write(self.root, ["demo-one"])
        answer = self.notice({"part": "skills"})
        self.assertEqual(sorted(set(answer) - {"language"}), ["ok"])
        self.assertEqual(self.board.pins.names, ["demo-one"])
        self.assertIn(("", "state"), self.hub.touched, "the stream is woken to carry the topic")

    def test_a_notice_that_is_no_pins_notice_reads_nothing(self) -> None:
        for body in ({"part": "skills", "task": NAME}, {"part": "skills", "task": "nothing-here"}, {"part": "pins"}, {"part": 5}, {}):
            self.notice(body)
        self.assertEqual(self.counter.call_count, 0)

    def test_the_menu_answers_with_the_pins_and_the_whole_list_when_none(self) -> None:
        full = self.request("POST", "/api/skill", {"step": "menu"}, cookie=self.pair())[1]["result"]
        self.assertEqual((full["pinned"], full["pins"], sorted(item["name"] for item in full["skills"])), (False, [], ["demo-one", "demo-two"]))
        self.skills({"op": "pin", "name": "demo-two", "on": True})
        only = self.request("POST", "/api/skill", {"step": "menu"}, cookie=self.pair())[1]["result"]
        self.assertEqual((only["pinned"], only["all"], [item["name"] for item in only["skills"]]), (True, 2, ["demo-two"]))

    def test_the_view_is_one_answer_with_the_pins_in_it(self) -> None:
        self.skills({"op": "pin", "name": "demo-one", "on": True})
        view = self.skills({"op": "view"})[1]["result"]["view"]
        self.assertEqual((view["pins"], view["total"]), (["demo-one"], 2))
        self.assertEqual([place["key"] for place in view["places"]][:2], ["harness", "shelf"])


class SkillPinRateTests(PinBase):
    rate = 3

    def test_the_notice_keeps_its_rate_limit(self) -> None:
        for number in range(20):
            skillpins.write(self.root, [f"name-{number}"])
            self.assertEqual(sorted(set(self.notice({"part": "skills"})) - {"language"}), ["ok"])
        self.assertLessEqual(self.counter.call_count, 6)  # 3 a second; the run may cross one second
        self.assertGreater(self.counter.call_count, 0)


class WiringTests(HubCase):
    def test_the_hub_lives_with_the_board_and_the_page_embeds_its_numbers(self) -> None:
        self.assertTrue(self.hub.started)
        page = self.request("GET", "/")[1]["text"]
        embedded = json.loads(re.search(r'<script type="application/json" id="data">(.*?)</script>', page, re.S).group(1))
        self.assertEqual((embedded["core"], embedded["epoch"], embedded["seq"]), ("hub", "e1", 1))
        data = self.request("POST", "/api/board")[1]
        self.assertEqual([row["name"] for row in data["rows"]], [NAME])  # from the hub's answer, which is the build here

    def test_a_post_that_can_change_a_task_touches_the_hub_and_a_read_does_not(self) -> None:
        self.hub.touched.clear()
        for path in ("/api/board", "/api/ready", "/api/status", "/api/state"):
            self.request("POST", path, {"topics": ["rows"]})
        self.assertEqual(self.hub.touched, [])
        self.request("POST", "/api/act", {"action": "pause", "task": TASK})
        self.assertEqual(self.hub.touched, [(NAME, "state")])  # 1.9.x: the body names the task; the hub is told its short name

    def test_the_polled_reads_do_not_touch_the_hub_and_a_write_does(self) -> None:
        cookie = self.pair()
        self.hub.touched.clear()
        for path, body in (("/api/desk", {"task": NAME}), ("/api/part", {"task": NAME, "part": "core"}), ("/api/part", {"task": NAME, "part": "files"}), ("/api/super", {}), ("/api/super/talk", {}), ("/api/super/pulse", {}), ("/api/act", {"action": "pause", "task": TASK, "step": "preview"}),
                           ("/api/batch", {"step": "preview"}), ("/api/close", {"task": TASK, "step": "steps"}),
                           ("/api/create", {"step": "options"}), ("/api/create", {"step": "preview", "name": "x"}), ("/api/send", {"task": TASK, "kind": "answer", "body": "x", "step": "preview"}),
                           ("/api/run", {"op": "read", "id": "none"}), ("/api/run", {"op": "latest", "task": TASK})):
            self.request("POST", path, body, cookie=cookie)
        self.assertEqual(self.hub.touched, [])
        self.request("POST", "/api/act", {"action": "pause", "task": TASK}, cookie=cookie)
        self.assertEqual(self.hub.touched, [(NAME, "state")])  # 1.9.x: the body names the task; the hub is told its short name

    def test_the_same_paths_touch_the_hub_when_the_call_is_no_read(self) -> None:
        """No step is the act, and so is a step the read table does not name."""
        cookie = self.pair()
        for path, body in (("/api/create", {}), ("/api/create", {"step": "steps"}), ("/api/send", {"task": TASK}), ("/api/send", {"task": TASK, "step": "act"}), ("/api/run", {"op": "start", "task": TASK}), ("/api/run", {"op": "stop", "id": "none"})):
            self.hub.touched.clear()
            self.request("POST", path, body, cookie=cookie)
            deadline = time.time() + 5
            while not self.hub.touched and time.time() < deadline:
                time.sleep(0.01)
            self.assertEqual(len(self.hub.touched), 1, (path, body))

    def test_a_task_page_that_knows_more_than_the_hub_tells_it_once(self) -> None:
        cookie = self.pair()
        desk = self.request("POST", "/api/desk", {"task": NAME}, cookie=cookie)[1]["desk"]
        self.assertIn("state", desk)
        same = {key: desk.get(key) for key in boardserve.Board.HUB_SAME}
        self.hub.rows = {NAME: {"name": NAME, "v": 1, **same}}
        self.hub.touched.clear()
        self.request("POST", "/api/desk", {"task": NAME}, cookie=cookie)
        self.assertEqual(self.hub.touched, [])  # the page and the row agree: a read stays a read
        self.hub.rows = {NAME: {"name": NAME, "v": 1, **same, "state": "something-older"}}
        for _ in range(3):  # the page is polled: the hub is told once for this difference, not at every poll
            self.request("POST", "/api/desk", {"task": NAME}, cookie=cookie)
        self.assertEqual(self.hub.touched, [(NAME, "state")])
        self.hub.rows = {NAME: {"name": NAME, "v": 2, **same}}  # the hub caught up
        self.request("POST", "/api/desk", {"task": NAME}, cookie=cookie)
        self.hub.rows = {NAME: {"name": NAME, "v": 2, **same, "state": "something-older"}}  # and falls behind again
        self.request("POST", "/api/desk", {"task": NAME}, cookie=cookie)
        self.assertEqual(self.hub.touched, [(NAME, "state"), (NAME, "state")])

    def test_a_hub_that_raises_does_not_break_the_task_page(self) -> None:
        cookie = self.pair()
        with mock.patch.object(self.hub, "current", side_effect=RuntimeError("down")):
            status, desk, _ = self.request("POST", "/api/desk", {"task": NAME}, cookie=cookie)
        self.assertEqual(status, 200)
        self.assertIn("state", desk["desk"])

    def test_the_page_embeds_the_numbers_of_the_snapshot_its_rows_came_from(self) -> None:
        self.hub.drift = True  # an event comes right after each answer
        page = self.request("GET", "/")[1]["text"]
        embedded = json.loads(re.search(r'<script type="application/json" id="data">(.*?)</script>', page, re.S).group(1))
        self.assertEqual(embedded["seq"], self.hub.answered[-1])
        self.assertLess(embedded["seq"], self.hub.seq)

    def test_the_page_of_a_task_embeds_the_numbers_too(self) -> None:
        page = self.request("GET", f"/task/{NAME}")[1]["text"]
        embedded = json.loads(re.search(r'<script type="application/json" id="data">(.*?)</script>', page, re.S).group(1))
        self.assertEqual((embedded["core"], embedded["epoch"], embedded["seq"]), ("hub", "e1", 1))
        self.assertIn("desk", embedded)

    def test_the_hub_stops_with_the_board(self) -> None:
        self.assertFalse(self.hub.stopped)
        self.stop()
        self.assertTrue(self.hub.stopped)


def checker_threads() -> int:
    return sum(1 for thread in threading.enumerate() if thread.name == "hubcompare")


class CompareOffTests(HubCase):
    def test_without_the_variable_no_thread_and_the_meter_has_the_hub_without_compare(self) -> None:
        self.assertEqual(checker_threads(), 0)
        result = self.request("POST", "/api/meter")[1]
        self.assertEqual({key: value for key, value in result["hub"].items() if key != "looks"}, {"epoch": "e1", "seq": 1, "rows": 1})  # `looks`: the pages that look (the fake hub has no scan)


class CompareOnTests(HubCase):
    def make_link(self) -> Any:
        from modules.task import statehub
        real = boardserve.new_checker
        seen: List[Any] = []

        def quick(hub: Any, every: float) -> Any:
            self.every = every
            hub.differs = [{"task": NAME, "field": "stage"}]  # memory and a fresh build differ in both looks
            seen.append(real(hub, 0.05))
            return seen[0]

        patches = [mock.patch.dict(os.environ, {"HARNESS_HUB_COMPARE": "5"}), mock.patch.object(boardserve, "new_checker", quick),
                   mock.patch.object(statehub, "LOOK_GAP", 0.0), mock.patch.object(statehub, "LOOK_MAX", 0.1)]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        return super().make_link()

    def test_the_checker_runs_the_meter_shows_its_result_and_it_stops_with_the_board(self) -> None:
        self.assertEqual(self.every, 5.0)
        self.assertEqual(checker_threads(), 1)
        deadline = time.time() + 10
        compare: Dict[str, Any] = {}
        while time.time() < deadline and not compare.get("rounds"):
            time.sleep(0.05)
            compare = self.request("POST", "/api/meter")[1]["hub"].get("compare", {})
        self.assertGreaterEqual(compare["rounds"], 1)
        self.assertEqual(compare["mismatch_rounds"], compare["rounds"])
        self.assertEqual(compare["last"], [{"task": NAME, "field": "stage"}])
        self.assertGreater(compare["at"], 0)
        self.stop()
        self.assertEqual(checker_threads(), 0)


class RealHubMeterTests(ServeCase):
    """The real `start_hub` with the real `statehub.Hub` and a tiny build: the key comes from the real endpoint."""
    check = ""

    def make_link(self) -> Any:
        override = config.override_path(self.root, "task")
        override.parent.mkdir(parents=True, exist_ok=True)
        override.write_text(json.dumps({"board": {"core": "hub"}}), encoding="utf-8")
        env = {"HARNESS_HUB_COMPARE": self.check} if self.check else {}
        for patch in (mock.patch.dict(os.environ, env), mock.patch.object(boardserve.Board, "_rows_once", lambda self: {"rows": [{"name": "alpha"}], "hidden": 0})):
            patch.start()
            self.addCleanup(patch.stop)
        return None

    def test_hub_key_without_the_checker(self) -> None:
        if self.check:
            self.skipTest("the checked class has its own test")
        answer = self.request("POST", "/api/meter")[1]
        self.assertIn("result", answer)
        self.assertEqual((answer["hub"]["rows"], sorted(answer["hub"])), (1, ["epoch", "looks", "rows", "scan", "seq"]))  # 1.9.x: where the safety-net scan and the pages that look stand
        self.assertEqual(checker_threads(), 0)


class RealHubMarksTests(RealHubMeterTests):
    """The hub builds by itself when what the link keeps in memory changes (no touch, no file)."""

    def make_link(self) -> Any:
        found: List[Any] = []
        self.boards = found
        original = boardserve.Board.start_hub

        def start_hub(board: Any) -> None:
            found.append(board)
            original(board)

        patch = mock.patch.object(boardserve.Board, "start_hub", start_hub)
        patch.start()
        self.addCleanup(patch.stop)
        return super().make_link()

    def test_changed_pulse_makes_the_hub_build(self) -> None:
        board = self.boards[0]
        hub = board.hub
        hub.stop()  # the test steps the hub with its own clock
        mark = ["one"]
        board.link.pulses = lambda: {"alpha": mark[0]}  # 1.9.x: the marks are a dict, one piece of the pulse for each bound task
        now = [time.monotonic() + 100.0]
        hub._clock = lambda: now[0]
        hub.step()
        for _ in range(2):  # a name the board cannot place alone (the first look at the pulse) is built as a change nobody could name, after the pause
            now[0] += statehub.BUILD_GAP_MAX + 1
            hub.step()
        before = hub.builds()
        now[0] += 0.3
        hub.step()
        self.assertEqual(hub.builds(), before)  # nothing changed: no build
        mark[0] = "two"
        now[0] += 0.3
        hub.step()
        now[0] += 0.3
        hub.step()
        self.assertEqual(hub.builds(), before + 1)
        now[0] += 0.3
        hub.step()
        self.assertEqual(hub.builds(), before + 1)


class RealHubMeterCheckedTests(RealHubMeterTests):
    check = "30"

    def test_hub_key_with_the_checker(self) -> None:
        answer = self.request("POST", "/api/meter")[1]
        self.assertEqual(sorted(answer["hub"]), ["compare", "epoch", "looks", "rows", "scan", "seq"])
        self.assertEqual(answer["hub"]["compare"]["rounds"], 0)
        self.assertEqual(checker_threads(), 1)


class RealHubTouchTests(ServeCase):
    """1.9.x: the real hub with two rows and a real server: which task a POST marks. The refresher is stopped, so only the marks the requests make can move."""

    def make_link(self) -> Any:
        override = config.override_path(self.root, "task")
        override.parent.mkdir(parents=True, exist_ok=True)
        override.write_text(json.dumps({"board": {"core": "hub"}}), encoding="utf-8")
        found: List[Any] = []
        self.boards = found
        original = boardserve.Board.start_hub

        def start_hub(board: Any) -> None:
            found.append(board)
            original(board)

        for patch in (mock.patch.object(boardserve.Board, "_rows_once", lambda self: {"rows": [{"name": "alpha"}, {"name": "beta"}], "hidden": 0}), mock.patch.object(boardserve.Board, "_rows_first", lambda self: {"rows": [{"name": "alpha"}, {"name": "beta"}], "hidden": 0}), mock.patch.object(boardserve.Board, "start_hub", start_hub)):
            patch.start()
            self.addCleanup(patch.stop)
        return None

    def setUp(self) -> None:
        super().setUp()
        self.hub = self.boards[0].hub
        self.hub.stop()  # the refresher would count `marks` of the link: this test looks at the requests only
        self.hub.current()

    def marks(self) -> Any:
        return (self.hub.mark("alpha"), self.hub.mark("beta"))

    def assertMarks(self, want: Any) -> None:
        """The board touches the hub after the answer is written (`touching` runs in `finally`), so a client can read the answer first: wait up to 2 s for the marks, then compare."""
        until = time.monotonic() + 2.0
        while self.marks() != want and time.monotonic() < until:
            time.sleep(0.01)
        self.assertEqual(self.marks(), want)

    def post(self, path: str, body: Dict[str, Any], **kw: Any) -> int:
        return self.request("POST", path, body, **kw)[0]

    def test_a_post_that_names_a_task_marks_that_task_only(self) -> None:
        alpha, beta = self.marks()
        self.post("/api/act", {"action": "pause", "task": "alpha"})
        self.assertMarks((alpha + 1, beta))
        self.post("/api/act", {"action": "pause", "task": f"{tasks_dir()}/beta"})  # the folder path names the same row
        self.assertMarks((alpha + 1, beta + 1))

    def test_a_post_that_names_no_task_marks_every_task(self) -> None:
        alpha, beta = self.marks()
        with mock.patch.object(boardserve.Board, "act", lambda self, *args, **kw: {}):  # the real `pause` with no name acts on the current task of the case, whose own notices would count too
            self.post("/api/act", {"action": "pause"})
        self.assertMarks((alpha + 1, beta + 1))

    def test_a_post_with_a_list_of_tasks_marks_each_once(self) -> None:
        alpha, beta = self.marks()
        with mock.patch.object(boardserve.Board, "paired", lambda self, token: True), mock.patch.object(boardserve.Board, "archive", lambda self, data: {}):  # archive asks for a paired browser; what it does to the files is not this test's
            self.assertEqual(self.post("/api/archive", {"tasks": ["alpha", "beta", "alpha"]}), 200)
        self.assertMarks((alpha + 1, beta + 1))

    def test_a_handler_that_answers_an_error_still_marks(self) -> None:
        alpha, beta = self.marks()
        status = self.post("/api/act", {"action": "pause", "task": "alpha"})  # `pause` needs no pairing; the task is not there, so the handler answers an error
        self.assertGreaterEqual(status, 400)
        self.assertMarks((alpha + 1, beta))

    def test_a_request_the_front_checks_refused_marks_nothing(self) -> None:
        before = self.marks()
        self.assertEqual(self.post("/api/act", {"action": "pause", "task": "alpha"}, header=False), 403)
        self.assertEqual(self.post("/api/act", {"action": "pause", "task": "alpha"}, host="evil.example"), 403)
        self.assertEqual(self.post("/api/act", {"action": "pause", "task": "alpha"}, origin="http://evil.example"), 403)
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)  # not a JSON object
        connection.request("POST", "/api/act", body="[1]", headers={"Host": f"127.0.0.1:{self.port}", boardserve.HEADER: "1"})
        self.assertEqual(connection.getresponse().status, 400)
        connection.close()
        self.assertMarks(before)

    def test_a_post_refused_because_the_browser_is_not_paired_marks_nothing(self) -> None:
        before = alpha, beta = self.marks()
        for path in ("/api/create", "/api/reach"):  # these answer `unpaired` inside their own branch
            self.assertEqual(self.post(path, {"task": "alpha"}), 403, path)
        self.assertMarks(before)
        self.post("/api/act", {"action": "pause", "task": "alpha"})  # a path that does not need pairing at the front still touches
        self.assertMarks((alpha + 1, beta))

    def test_a_quiet_post_marks_nothing(self) -> None:
        before = self.marks()
        for path, body in (("/api/board", {}), ("/api/desk", {"task": "alpha"}), ("/api/act", {"action": "pause", "task": "alpha", "step": "preview"}), ("/api/close", {"task": "alpha", "step": "steps"})):
            self.post(path, body)
        self.assertMarks(before)

    def test_row_name_takes_a_path_or_a_name(self) -> None:
        name = boardserve.Board.row_name
        self.assertEqual([name("alpha"), name(f"{tasks_dir()}/alpha"), name(f"{tasks_dir()}/alpha/"), name("a\\b"), name(""), name("/"), name(5)], ["alpha", "alpha", "alpha", "b", "", "", ""])  # type: ignore[arg-type]


class WatchedTests(unittest.TestCase):
    """1.9.x: `Board.watched` (the hook log of each open task, two speeds, from the hub's memory) and `Board.approvals_moved`, on a stub that carries only what they use."""

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.snap: Any = None
        stub = types.SimpleNamespace(root=self.root, lock=threading.Lock(), surfaces={}, approval_seen=None, hook_touching=False, SLOW_PARTS=boardserve.Board.SLOW_PARTS, row_name=boardserve.Board.row_name)
        stub.hub = types.SimpleNamespace(peek=lambda: self.snap)
        stub.task_is_open = lambda folder: (tasks.read(self.root, folder) or {}).get("status") == "open"
        for name in ("watched", "open_tasks", "surface_of", "approvals_moved", "watch_explain"):
            setattr(stub, name, getattr(boardserve.Board, name).__get__(stub))
        self.board = stub

    def make(self, name: str, session: str = "s1", status: str = "open", surface: str = "") -> str:
        folder = f"{tasks.TASKS_DIR}/{name}"
        state = self.root / folder / tasks.STATE_DIR / tasks.STATE_NAME
        state.parent.mkdir(parents=True)
        data = {"status": status, "session_id": session}
        if surface:
            data["surface"] = surface
        state.write_text(json.dumps(data), encoding="utf-8")
        return folder

    def test_the_hook_log_is_watched_fast_under_its_task_and_the_markdown_files_slow(self) -> None:
        folder = self.make("alpha", "s1")
        self.make("beta", "", )  # no session: no log entry
        self.make("gone", "s3", status="done")
        found = self.board.watched()
        log = str(session_log_path(self.root, "vscode", "s1"))
        self.assertEqual(found[log], "alpha")
        self.assertEqual(found[str(self.root / folder / ".task" / "task.json")], "alpha")
        self.assertEqual(found[str(self.root / folder / "TODO.md")], ("alpha", "slow"))
        for part in ("REQ.md", "PLAN.md", "TASK.md"):
            self.assertEqual(found[str(self.root / folder / part)], ("alpha", "slow"))
        self.assertEqual(found[str(approvals.path(self.root, approvals.ACTIONS))], "")
        self.assertEqual(found[str(self.root / tasks.TASKS_DIR)], "")  # a task made or removed outside the board moves the folder
        self.assertFalse(any("s3" in path.replace(str(self.root), "") for path in found))  # a closed task is not watched at all
        self.assertEqual(len([path for path, who in found.items() if who == "beta"]), 1)  # task.json only
        self.assertEqual(found[str(session_state_path(self.root, "vscode", "s1"))], "alpha")  # whether the session still holds the task, and its waits: a restore or another task's open moves no log

    def test_with_the_hook_service_up_no_per_task_watch_runs_but_the_sweep_of_the_five_key_files(self) -> None:
        folder = self.make("alpha", "s1")
        self.board.hook_touching = True
        found = self.board.watched()
        self.assertEqual(found[str(session_log_path(self.root, "vscode", "s1"))], ("alpha", "off"))  # 1.9.2 (P3): every hook call the service judges is told (`judged`): its log and state file are in the list but never looked at
        self.assertEqual(found[str(session_state_path(self.root, "vscode", "s1"))], ("alpha", "off"))
        for part in (".task/task.json", "TODO.md", "REQ.md", "PLAN.md", "TASK.md"):
            self.assertEqual(found[str(self.root / folder / part)], ("alpha", "sweep"), part)  # the net for a hand edit: one look every 15 minutes
        self.assertEqual(found[str(approvals.path(self.root, approvals.ACTIONS))], "")
        self.assertEqual(found[str(self.root / tasks.TASKS_DIR)], "")
        self.board.hook_touching = False
        self.assertEqual(self.board.watched()[str(session_log_path(self.root, "vscode", "s1"))], "alpha")
        self.assertEqual(self.board.watched()[str(self.root / folder / ".task" / "task.json")], "alpha", "no hook service: nobody tells of a hook's write, so the file is fast as before")

    def test_a_task_that_rests_is_swept_only_whatever_the_service_does(self) -> None:
        folder = self.make("alpha", "s1")
        self.make("beta", "s2")
        self.board.hub = types.SimpleNamespace(peek=lambda: self.snap, dormant=lambda: frozenset({"alpha"}))
        found = self.board.watched()
        self.assertEqual(found[str(self.root / folder / "TASK.md")], ("alpha", "sweep"))
        self.assertEqual(found[str(session_log_path(self.root, "vscode", "s1"))], ("alpha", "off"))
        self.assertEqual(found[str(session_log_path(self.root, "vscode", "s2"))], "beta", "a task that is awake keeps the watch when no service tells")

    def test_open_view_gives_the_open_rows_with_the_hubs_marks_and_none_before_a_snapshot(self) -> None:
        marks = {"b": 4, "a": 2}
        self.snap = None
        self.board.hub = types.SimpleNamespace(peek=lambda: self.snap, mark=lambda name: marks[name])
        view = boardserve.Board.open_view.__get__(self.board)
        self.assertIsNone(view())
        self.snap = {"rows": {"b": {"task": "t/b", "status": "open", "session_id": "s2"}, "a": {"task": "t/a", "status": "open"}, "c": {"task": "t/c", "status": "done", "session_id": "s3"}}}
        self.assertEqual(view(), [{"task": "t/a", "name": "a", "session_id": "", "mark": 2}, {"task": "t/b", "name": "b", "session_id": "s2", "mark": 4}])
        self.board.hub = None
        self.assertIsNone(view())

    def test_the_tasks_that_wait_for_the_person_are_the_open_rows_whose_wait_is_a_real_one(self) -> None:
        """1.9.2 (final): the connection keeps the chats of these before the other idle ones (`board.chat_spare`)."""
        self.snap = None
        self.board.hub = types.SimpleNamespace(peek=lambda: self.snap)
        waiting = boardserve.Board.waiting_folders.__get__(self.board)
        self.assertEqual(waiting(), set())
        self.snap = {"rows": {"a": {"task": "t/a", "status": "open", "state": "waiting", "waiting_why": "question"},
                              "b": {"task": "t/b", "status": "open", "state": "waiting", "after_turn": "stopped"},
                              "c": {"task": "t/c", "status": "open", "state": "working", "waiting_why": "question"},
                              "d": {"task": "t/d", "status": "open", "state": "waiting", "waiting_why": "go-confirm"},
                              "e": {"task": "t/e", "status": "open", "state": "idle"},
                              "f": {"task": "t/f", "status": "done", "state": "waiting", "waiting_why": "question"}}}
        self.assertEqual(waiting(), {"t/a", "t/b"})
        self.board.hub = None
        self.assertEqual(waiting(), set())

    def test_the_binding_the_look_wrote_touches_the_hub(self) -> None:
        touched: List[str] = []
        self.board.hub = types.SimpleNamespace(touch=touched.append)
        self.board.row_name = boardserve.Board.row_name
        boardserve.Board.told_written.__get__(self.board)(f"{tasks.TASKS_DIR}/alpha")
        self.assertEqual(touched, ["alpha"])
        self.board.hub = None
        boardserve.Board.told_written.__get__(self.board)("x")  # no hub: nothing

    def test_a_judged_call_touches_the_row_of_its_session_only(self) -> None:
        touched: List[str] = []
        self.snap = {"rows": {"shown": {"task": "t/shown", "status": "open", "session_id": "s1"}, "off": {"task": "t/off", "status": "done", "session_id": "s2"}}}
        self.board.hub = types.SimpleNamespace(peek=lambda: self.snap, touch=touched.append)
        self.board.session_rows = (None, {})
        judged = boardserve.Board.judged.__get__(self.board)
        judged("s1")
        judged("s2")  # a closed task holds no session
        judged("nobody")
        self.assertEqual(touched, ["shown"])
        self.snap = {"rows": {"later": {"task": "t/later", "status": "open", "session_id": "s9"}}}  # another snapshot: the dict is made again
        judged("s9")
        self.assertEqual(touched, ["shown", "later"])
        self.board.hub = None
        judged("s9")  # no hub: nothing, no error
        self.assertEqual(touched, ["shown", "later"])

    def test_a_read_only_call_marks_the_row_but_keeps_the_kept_walk_and_any_other_kind_drops_it(self) -> None:
        told: List[tuple] = []
        self.snap = {"rows": {"shown": {"task": "t/shown", "status": "open", "session_id": "s1"}}}
        self.board.hub = types.SimpleNamespace(peek=lambda: self.snap, touch=lambda name, part="state", walk=True: told.append((name, walk)))
        self.board.session_rows = (None, {})
        judged = boardserve.Board.judged.__get__(self.board)
        for kind in ("read", "search", "meta", "web", "skill"):
            judged("s1", kind)
        self.assertEqual(told, [("shown", False)] * 5)
        del told[:]
        for kind in ("edit", "create", "terminal", "mcp", "subagent", "ask", "other", "", "never heard of"):
            judged("s1", kind)
        judged("s1")  # no kind at all, as before
        self.assertEqual(told, [("shown", True)] * 10)

    def test_a_hub_that_does_not_know_walk_is_touched_as_before(self) -> None:
        touched: List[str] = []
        self.snap = {"rows": {"shown": {"task": "t/shown", "status": "open", "session_id": "s1"}}}
        self.board.hub = types.SimpleNamespace(peek=lambda: self.snap, touch=touched.append)
        self.board.session_rows = (None, {})
        boardserve.Board.judged.__get__(self.board)("s1", "read")
        self.assertEqual(touched, ["shown"])

    def test_the_surface_of_the_session_names_the_log_folder(self) -> None:
        self.make("alpha", "s1", surface="cli")
        self.assertIn(str(session_log_path(self.root, "cli", "s1")), self.board.watched())

    def test_with_a_snapshot_the_list_comes_from_memory(self) -> None:
        folder = self.make("alpha", "s1")
        self.snap = {"rows": {"shown": {"task": folder, "status": "open", "session_id": "s1"}, "off": {"task": f"{tasks.TASKS_DIR}/off", "status": "done", "session_id": "s2"}}}
        with mock.patch.object(tasks, "folders", side_effect=AssertionError("disk")), mock.patch.object(boardserve.Board, "task_is_open", side_effect=AssertionError("disk")):
            found = self.board.watched()
        self.assertEqual(found[str(self.root / folder / ".task" / "task.json")], "shown")  # the name the hub holds the row under
        self.assertFalse(any("off" in path for path in found))

    def entries(self, *items: Dict[str, Any]) -> str:
        path = approvals.path(self.root, approvals.ACTIONS)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"entries": list(items)}), encoding="utf-8")
        return str(path)

    def test_approvals_mark_only_the_task_whose_entries_changed(self) -> None:
        a, b = f"{tasks.TASKS_DIR}/alpha", f"{tasks.TASKS_DIR}/beta"
        path = self.entries({"code": "1", "task": a, "n": 1}, {"code": "2", "task": b, "n": 1})
        self.assertIsNone(self.board.approvals_moved(path))  # the first look has nothing to compare with
        self.assertEqual(self.board.approvals_moved(path), [])
        self.entries({"code": "1", "task": a, "n": 2}, {"code": "2", "task": b, "n": 1})
        self.assertEqual(self.board.approvals_moved(path), ["alpha"])
        self.entries({"code": "2", "task": b, "n": 1}, {"code": "3", "task": b, "n": 1})  # alpha's entry went, beta got one
        self.assertEqual(self.board.approvals_moved(path), ["alpha", "beta"])

    def test_an_entry_with_no_task_or_an_unreadable_file_marks_all(self) -> None:
        a = f"{tasks.TASKS_DIR}/alpha"
        path = self.entries({"code": "1", "task": a})
        self.board.approvals_moved(path)
        self.entries({"code": "1", "task": a}, {"code": "9", "session_id": "x"})  # a call that belongs to no task
        self.assertIsNone(self.board.approvals_moved(path))
        self.assertEqual(self.board.approvals_moved(path), [])  # the same entry again is no move
        Path(path).write_text("{half", encoding="utf-8")
        self.assertIsNone(self.board.approvals_moved(path))
        self.assertIsNone(self.board.approvals_moved(str(self.root / "missing.json")))

    def test_a_failed_read_keeps_the_last_good_baseline(self) -> None:
        a = f"{tasks.TASKS_DIR}/alpha"
        path = self.entries({"code": "1", "task": a, "n": 1})
        self.board.approvals_moved(path)
        Path(path).write_text("{half", encoding="utf-8")
        self.assertIsNone(self.board.approvals_moved(path))
        self.entries({"code": "1", "task": a, "n": 2})  # changed while it could not be read
        self.assertEqual(self.board.approvals_moved(path), ["alpha"])

    def test_the_explain_dispatcher_answers_for_the_approvals_file_only(self) -> None:
        a = f"{tasks.TASKS_DIR}/alpha"
        path = self.entries({"code": "1", "task": a, "n": 1})
        self.board.watch_explain(path)  # baseline
        self.assertIsNone(self.board.watch_explain(str(self.root / tasks.TASKS_DIR)))  # any other path: all
        self.assertEqual(self.board.approval_seen is not None, True)  # and the baseline is kept
        self.entries({"code": "1", "task": a, "n": 2})
        self.assertEqual(self.board.watch_explain(path), ["alpha"])

    def test_the_approvals_file_is_read_only_when_it_moved(self) -> None:
        path = self.entries({"code": "1", "task": f"{tasks.TASKS_DIR}/alpha"})
        calls: List[Any] = []
        real = Path.read_text

        def counted(self: Path, *a: Any, **k: Any) -> str:
            calls.append(str(self))
            return real(self, *a, **k)

        from modules.task import statehub
        hub = statehub.Hub(lambda: {"rows": [{"name": "alpha"}]}, watch=lambda: {path: ""}, clock=lambda: 1000.0 + self.tick[0])
        hub.explain = self.board.watch_explain
        self.tick = [0.0]
        with mock.patch.object(Path, "read_text", counted):
            hub.step()
            for _ in range(3):
                self.tick[0] += statehub.WATCH_EVERY + 0.1
                hub.step()
            self.assertEqual([c for c in calls if c == path], [])  # nothing moved: no read
            time.sleep(0.01)
            self.entries({"code": "1", "task": f"{tasks.TASKS_DIR}/alpha", "n": 2})
            self.tick[0] += statehub.WATCH_EVERY + 0.1
            hub.step()
            self.assertEqual([c for c in calls if c == path], [path])


class PartialBuildTests(ServeCase):
    """1.9.x step 33: a build of the marked tasks only gives what a build of everything gives. The real board and the real hub, three real tasks; the refresher is stopped and the tests call `_rows_part` and `_rows_once` themselves."""

    def make_link(self) -> Any:
        override = config.override_path(self.root, "task")
        override.parent.mkdir(parents=True, exist_ok=True)
        override.write_text(json.dumps({"board": {"core": "hub"}}), encoding="utf-8")
        found: List[Any] = []
        self.boards = found
        original = boardserve.Board.start_hub

        def start_hub(board: Any) -> None:
            found.append(board)
            original(board)

        patch = mock.patch.object(boardserve.Board, "start_hub", start_hub)
        patch.start()
        self.addCleanup(patch.stop)
        return None

    def setUp(self) -> None:
        super().setUp()
        self.addCleanup(meter.enable, False)
        meter.enable(True)
        self.board = self.boards[0]
        self.hub = self.board.hub
        self.hub.stop()
        self.hub.dormant_after = 0  # 1.9.2 (P3): these tests step the clock by hours and expect every open task to be looked at; the rule has its own tests
        for name in ("job2", "job3"):
            self.prompt("start", "sess-" + name)
            self.new(name=name, session="sess-" + name)
        self.now = [time.monotonic() + 1000.0]
        self.hub._clock = lambda: self.now[0]  # noqa: SLF001
        self.board.looks.clock = lambda: self.now[0]
        self.board.looks.seen("test", True, stream=True)  # 1.9.x: the hub's timers run while a page looks
        self.hub._wake_full = False  # noqa: SLF001 - the tests ask for the scan they want
        self.hub._last_scan = self.now[0]  # noqa: SLF001
        self.hub.touch()  # nobody named it: everything is built, so the three tasks are in the snapshot
        self.step(0.5)
        self.step(statehub.WATCH_EVERY + 0.1)  # what the files moved since (the agent's mark on job1) is seen and built now, so the tests start from a quiet hub
        self.step(statehub.COALESCE + 0.1)
        self.step(statehub.COALESCE + 0.1)

    def step(self, seconds: float) -> None:
        self.now[0] += seconds
        self.hub.step()

    def count(self, name: str) -> int:
        for row in meter.snapshot().get("rows", []):
            if row.get("name") == name:
                return int(row.get("n", 0))
        return 0

    def mark(self, name: str, why: str = "stopped", since: str = "2026-10-21T00:00:00+00:00") -> None:
        with task_ops.locked(self.root, f"{tasks.TASKS_DIR}/{name}") as data:
            data["waiting"] = {"since": since, "why": why}

    def part(self, *names: str, tick: bool = False) -> Any:
        return self.board._rows_part(frozenset(names), tick, self.hub.current(), self.hub._aux)  # noqa: SLF001

    def whole(self) -> Dict[str, Any]:
        return self.hub._strip(self.board._rows_once())[0]  # noqa: SLF001

    def assertSameAs(self, part: Any) -> None:
        """The partial answer and a build from the files differ in no field but the time fields; the rows come in the same order."""
        self.assertIsNotNone(part)
        full = self.whole()
        found, _aux = self.hub._strip(part)  # noqa: SLF001
        self.assertEqual([row["name"] for row in found["rows"]], [row["name"] for row in full["rows"]])
        self.assertEqual(statehub._paths(found, full), [])  # noqa: SLF001

    def test_one_task_that_changed_gives_what_everything_gives(self) -> None:
        self.assertSameAs(self.part("job2"))  # nothing changed yet
        self.mark("job2")
        part = self.part("job2")
        self.assertSameAs(part)
        row = next(item for item in part["rows"] if item["name"] == "job2")
        self.assertEqual((row["state"], row["waiting_why"]), ("waiting", "stopped"))
        self.assertEqual(part["_aux"]["computed"], 1)

    def test_a_change_of_one_task_moves_the_order_of_the_others(self) -> None:
        """The cross-task value: the list is ordered by the state and the longest wait, so a task that waits since before the others goes to the top, whatever the snapshot said."""
        self.mark("job2", since="2026-10-22T00:00:00+00:00")
        self.mark("job3", since="2026-10-23T00:00:00+00:00")
        self.step(statehub.COALESCE + 0.1)  # the hub sees both
        self.hub.touch("job2")
        self.hub.touch("job3")
        self.step(statehub.COALESCE + 0.1)
        before = [row["name"] for row in self.hub.current()["rows"].values() if row["state"] == "waiting"]
        self.mark("job3", since="2026-09-01T00:00:00+00:00")  # job3 has waited the longest now
        part = self.part("job3")
        self.assertSameAs(part)
        self.assertEqual(part["rows"][0]["name"], "job3")
        self.assertNotEqual(before[0], "job3")

    def test_time_goes_on_for_the_rows_that_were_not_built(self) -> None:
        self.mark("job2")
        self.hub.touch("job2")
        self.step(statehub.COALESCE + 0.1)
        waited = {row["name"]: row["waited_s"] for row in self.hub.current()["rows"].values()}
        real = time.time()
        with mock.patch("time.time", lambda: real + 200):  # the clock of the files and of the rows is the wall clock
            part = self.part("job3")
        later = {row["name"]: row["waited_s"] for row in part["rows"]}
        self.assertIsNotNone(waited["job2"])
        self.assertAlmostEqual(later["job2"] - waited["job2"], 200, delta=2)  # not built, and its wait still went on

    def test_two_waits_less_than_a_second_apart_keep_the_order_a_build_at_that_moment_gives(self) -> None:
        """Seen on a lab copy with the hub checker on: a kept row's wait was its old count plus the rounded seconds since, so two rows whose waits started 0.6 s apart came out one second
        apart in the other order. Counted from the wait's start (`waiting_from`), a kept row says what a build at that moment says."""
        self.mark("job2", since="2026-10-21T00:00:00.000000+00:00")
        self.mark("job3", since="2026-10-21T00:00:00.600000+00:00")
        self.hub.touch("job2")
        self.hub.touch("job3")
        self.step(statehub.COALESCE + 0.1)
        start = datetime.datetime(2026, 10, 21, tzinfo=datetime.timezone.utc).timestamp()
        for fraction in (0.1, 0.3, 0.55, 0.7, 0.9):
            moment = start + 3_000_000 + fraction
            with mock.patch("time.time", lambda: moment):
                part = self.part("job1")
            rows = {row["name"]: row for row in part["rows"]}
            for name, since in (("job2", start), ("job3", start + 0.6)):
                self.assertEqual(rows[name]["waited_s"], int(round(moment - since)), (fraction, name))
            waiting = [row["name"] for row in part["rows"] if row["name"] in ("job2", "job3")]
            if rows["job2"]["waited_s"] != rows["job3"]["waited_s"]:
                self.assertEqual(waiting, ["job2", "job3"], fraction)  # the longer wait first

    def test_a_task_the_snapshot_does_not_hold_or_that_closed_is_a_build_of_everything(self) -> None:
        self.assertIsNone(self.part("nothere"))
        self.assertIsNone(self.part())  # no name and no clock: doubtful
        self.assertIsNone(self.board._rows_part(frozenset({"job2"}), False, self.hub.current(), None))  # noqa: SLF001
        self.assertIsNone(self.board._rows_part(frozenset({"job2"}), False, self.hub.current(), dict(self.hub._aux, dup=True)))  # noqa: SLF001
        with task_ops.locked(self.root, f"{tasks.TASKS_DIR}/job3") as data:
            data["status"] = "closed"
        policy = config.override_path(self.root, "task")
        policy.write_text(json.dumps({"board": {"core": "hub", "closed_shown": 0}}), encoding="utf-8")
        self.assertIsNone(self.part("job3"))  # the closed ones no longer fit in the list: the rows that stay depend on the whole table

    def test_what_the_answer_shows_besides_the_rows_is_built_with_no_row(self) -> None:
        part = self.part(statehub.TAIL)
        self.assertSameAs(part)
        self.assertEqual(part["_aux"]["computed"], 0)
        self.assertTrue(self.board.marks()[""][-1][:2] == (self.board.link.status().get("bound"), self.board.link.status().get("unbound")))

    def test_the_first_build_in_two_steps_gives_the_open_rows_a_build_of_everything_gives(self) -> None:
        with task_ops.locked(self.root, f"{tasks.TASKS_DIR}/job3") as data:
            data["status"] = "closed"
        first = self.board._rows_first()  # noqa: SLF001
        whole = self.whole()
        self.assertNotIn("_aux", first)
        self.assertEqual([row["name"] for row in first["rows"]], [row["name"] for row in whole["rows"] if row["status"] == "open"])
        for row in first["rows"]:
            mine = next(item for item in whole["rows"] if item["name"] == row["name"])
            self.assertEqual(statehub._paths(row, mine, "", ("warn",)), [], row["name"])  # noqa: SLF001
            self.assertEqual(row["warn"], [], row["name"])  # the cost rule looks at the closed tasks, which this build has not: nothing unconfirmed is drawn, the build of everything brings it
        self.assertIsNotNone(self.hub.first_build)

    def test_a_row_at_work_says_when_it_stops_by_the_clock_and_one_that_is_past_it_says_nothing(self) -> None:
        row = self.hub.current()["rows"]["job2"]
        self.assertTrue(row["active"])
        limit = boardserve.tasklife.active_limit(self.root)
        due = self.board._clock_due(row)  # noqa: SLF001
        self.assertIsNotNone(due)
        self.assertLessEqual(abs(due - (time.time() + limit - boardserve.tasklife.log_age(self.root, tasks.read(self.root, row["task"]))[0] + 1.0)), 2.0)
        log = session_log_path(self.root, "vscode", "sess-job2")
        old = time.time() - limit - 50
        os.utime(log, (old, old))
        self.assertIsNone(self.board._clock_due(dict(row, active=True)))  # noqa: SLF001
        self.assertEqual(self.board._deadlines({"rows": {"a": {"due": 5.0}, "b": {}}}), {"a": 5.0})  # noqa: SLF001
        self.assertIsNone(self.board._clock_due(dict(row, status="closed")))  # noqa: SLF001

    def test_a_row_that_goes_quiet_by_the_clock_is_built_at_its_time_and_the_check_finds_nothing(self) -> None:
        """The board is quiet after a busy one: the row of a task whose last call was `active_seconds` ago turns quiet with no file moving. Built at its own time, one row, so a build from the start finds the same."""
        policy = config.override_path(self.root, "task")
        policy.write_text(json.dumps({"board": {"core": "hub", "active_seconds": 10}}), encoding="utf-8")
        stamp = time.time()
        for name in ("job2", "job3"):
            os.utime(session_log_path(self.root, "vscode", "sess-" + name), (stamp, stamp))
            self.hub.touch(name)
        self.step(statehub.COALESCE + 0.1)
        self.step(statehub.COALESCE + 0.1)
        row = self.hub.current()["rows"]["job2"]
        self.assertTrue(row["active"])
        self.assertIn("due", self.hub._aux["rows"]["job2"])  # noqa: SLF001
        shift = 12.0
        real = time.time
        before = (self.count("hub.build.part"), self.count("hub.build.full"))
        self.hub._wall = lambda: real() + shift  # noqa: SLF001
        with mock.patch("time.time", lambda: real() + shift):
            self.step(shift)  # the time has come: the deadline touches the row, the next step builds it
            self.step(statehub.COALESCE + 0.1)
            self.step(statehub.COALESCE + 0.1)
            now_row = self.hub.current()["rows"]["job2"]
            self.assertEqual((now_row["active"], now_row["state"]), (False, "quiet"))
            self.assertEqual(self.count("hub.build.full"), before[1])  # one row, no build of everything
            self.assertGreater(self.count("hub.build.part"), before[0])
            self.assertEqual(self.hub.compare(), [])

    def test_a_task_that_closes_and_opens_again_is_built_alone_and_gives_what_everything_gives(self) -> None:
        with task_ops.locked(self.root, f"{tasks.TASKS_DIR}/job3") as data:
            data["status"] = "closed"
        part = self.part("job3")
        self.assertSameAs(part)
        self.assertEqual(part["_aux"]["computed"], 1)
        self.hub.touch("job3")
        self.step(statehub.COALESCE + 0.1)
        self.assertEqual(self.hub.current()["rows"]["job3"]["status"], "closed")
        self.assertEqual(self.hub.compare(), [])
        with task_ops.locked(self.root, f"{tasks.TASKS_DIR}/job3") as data:
            data["status"] = "open"
        part = self.part("job3")
        self.assertSameAs(part)
        self.assertEqual(part["_aux"]["computed"], 1)

    def test_the_cost_rule_of_the_open_rows_follows_a_closed_task_of_their_kind(self) -> None:
        """A closed task's credits are what the cost rule of the open ones of its kind compares with: closing one alone moves those rows' `warn` as a build of everything does."""
        import modules.task.taskboard as taskboard

        seen: List[Any] = []
        real = taskboard.board_warn

        def spy(root: Any, row: Dict[str, Any], listed: List[Dict[str, Any]]) -> None:
            seen.append((row["name"], sorted(item["name"] for item in listed if item.get("status") == "closed")))
            real(root, row, listed)

        with task_ops.locked(self.root, f"{tasks.TASKS_DIR}/job3") as data:
            data["status"] = "closed"
        with mock.patch.object(taskboard, "board_warn", spy):
            part = self.part("job3")
        self.assertSameAs(part)
        self.assertIn(("job2", ["job3"]), seen)  # the open rows of the kind were worked out again with the closed one among the rows

    def test_a_task_just_made_is_built_alone_and_put_in_its_place(self) -> None:
        self.prompt("start", "sess-job4")
        self.new(name="job4", session="sess-job4")
        part = self.part("job4")
        self.assertSameAs(part)
        self.assertEqual(part["_aux"]["computed"], 1)
        self.assertIn("job4", [row["name"] for row in part["rows"]])
        self.assertEqual(part["_aux"]["folders"], sorted(part["_aux"]["folders"]))
        self.hub.touch("job4")
        self.step(statehub.COALESCE + 0.1)
        self.assertEqual(self.hub.current()["rows"]["job4"]["v"], 1)
        self.assertEqual(self.hub.compare(), [])

    def test_a_partial_build_does_not_look_at_the_knowledge_base_or_list_the_folders_again(self) -> None:
        asked: List[int] = []
        listed: List[int] = []
        real_found, real_folders = boardserve.company.found_in_place, tasks.folders
        with mock.patch.object(boardserve.company, "found_in_place", lambda root: (asked.append(1), real_found(root))[1]), mock.patch.object(tasks, "folders", lambda root: (listed.append(1), real_folders(root))[1]):
            self.whole()
            self.assertEqual((len(asked), len(listed) > 0), (1, True))
            asked.clear()
            listed.clear()
            self.mark("job2")
            self.part("job2")
            self.assertEqual((asked, listed), ([], []))
            self.board._kb_held = (self.board._kb_held[0] - boardserve.Board.KB_EVERY - 1, self.board._kb_held[1])  # noqa: SLF001 - the slow timer
            self.part("job2")
            self.assertEqual((len(asked), listed), (1, []))

    def test_a_judged_call_is_routine_only_when_it_is_a_read_that_was_allowed_for_a_task_at_work(self) -> None:
        read_ok = {"event": "PreToolUse", "outcome": "allowed"}
        self.assertEqual(self.hub.current()["rows"]["job2"]["state"], "working")
        routine = boardserve.Board.routine_call
        rows = self.hub.current()["rows"]
        self.assertTrue(routine(rows["job2"], read_ok))
        self.assertFalse(routine(rows["job2"], None))  # no facts: unknown is urgent
        self.assertFalse(routine(rows["job2"], {"event": "PreToolUse", "outcome": "denied"}))
        self.assertFalse(routine(rows["job2"], {"event": "PreToolUse", "outcome": "asked"}))
        self.assertFalse(routine(rows["job2"], {"event": "Stop", "outcome": "allowed"}))
        self.assertFalse(routine(rows["job2"], {"event": "PreToolUse", "outcome": ""}))
        self.assertFalse(routine(rows["job1"], read_ok))  # the task waits for the person: this is the first call after a wait
        self.assertFalse(routine({}, read_ok))
        quiet = dict(rows["job2"], state="quiet", active=False)
        self.assertFalse(routine(quiet, read_ok))  # a quiet row's first call turns it to working: told at once
        self.assertFalse(routine(quiet, read_ok, True))  # a call of the task is held: told at once
        for state in ("waiting", "paused", "unheld", "error", "broken", "closed", "new", "unknown state"):
            self.assertFalse(routine(dict(rows["job2"], state=state), read_ok), state)
        self.assertFalse(routine(dict(rows["job2"], ask={"x": 1}), read_ok))
        self.assertFalse(routine(dict(rows["job2"], status="closed"), read_ok))

    def test_the_real_board_is_wired_to_slice_the_light_build_and_a_build_of_everything(self) -> None:
        """The hub of the real board has the rows a clock can change and the folder check, so the light build and a change nobody could name are made a few rows at a time."""
        hub = self.hub
        self.assertIsNotNone(hub.clock_set)
        self.assertIsNotNone(hub.can_slice)
        self.assertEqual(set(hub.clock_set(hub.current())), set(self.board._clock_names(hub.current()["rows"])))  # noqa: SLF001
        self.assertTrue(hub.can_slice(hub._aux))  # noqa: SLF001
        self.assertFalse(hub.can_slice({"folders": []}))
        self.assertFalse(hub.can_slice(None))

    def test_the_board_tells_the_hub_which_tier_a_judged_call_is(self) -> None:
        read_ok = {"event": "PreToolUse", "outcome": "allowed"}
        board, hub = self.board, self.hub
        board.judged("sess-job2", "read", read_ok)
        self.assertEqual((set(hub._pend_names), set(hub._urg_names)), ({"job2"}, set()))  # noqa: SLF001
        board.judged("sess-job2", "read", {"event": "PreToolUse", "outcome": "denied"})
        self.assertEqual(set(hub._urg_names), {"job2"})  # noqa: SLF001
        self.step(statehub.COALESCE + 0.1)
        board.judged("sess-job3", "edit", read_ok)  # a write
        self.assertEqual(set(hub._urg_names), {"job3"})  # noqa: SLF001
        self.step(statehub.COALESCE + 0.1)
        board.judged("sess-job3", "read")  # a callback of before: no facts, urgent
        self.assertEqual(set(hub._urg_names), {"job3"})  # noqa: SLF001
        self.step(statehub.COALESCE + 0.1)
        board.judged("nobody", "read", read_ok)
        self.assertEqual(set(hub._pend_names), set())  # noqa: SLF001

    def test_a_closed_task_that_did_not_change_is_built_alone(self) -> None:
        with task_ops.locked(self.root, f"{tasks.TASKS_DIR}/job3") as data:
            data["status"] = "closed"
        self.hub.touch()
        self.step(statehub.COALESCE + 0.1)
        self.assertEqual(self.hub.current()["rows"]["job3"]["status"], "closed")
        self.assertSameAs(self.part("job3"))

    def test_the_hub_builds_the_marked_task_alone_and_the_check_finds_nothing(self) -> None:
        before = (self.count("hub.build.part"), self.count("hub.build.part.rows"), self.count("hub.build.full"))
        self.mark("job2")
        self.hub.touch("job2")
        self.step(statehub.COALESCE + 0.1)
        self.assertEqual((self.count("hub.build.part"), self.count("hub.build.part.rows"), self.count("hub.build.full")), (before[0] + 1, before[1] + 1, before[2]))
        self.assertEqual(self.hub.current()["rows"]["job2"]["state"], "waiting")
        self.assertEqual(self.hub.compare(), [])  # the check of HARNESS_HUB_COMPARE: the snapshot against a build from the start

    def test_a_touch_that_names_nobody_builds_everything(self) -> None:
        before = self.count("hub.build.full")
        self.hub.touch()
        self.step(statehub.COALESCE + 0.1)
        self.assertEqual(self.count("hub.build.full"), before + 1)

    def test_the_light_build_looks_at_the_rows_a_clock_can_change_only(self) -> None:
        names = self.board._clock_names(self.hub.current()["rows"])  # noqa: SLF001
        self.assertTrue(set(names) <= {"job1", "job2", "job3"})
        before = (self.count("hub.build.full"), self.count("hub.build.part"))
        self.step(statehub.LIGHT_EVERY + 1)
        self.assertEqual((self.count("hub.build.full"), self.count("hub.build.part")), (before[0], before[1] + 1))
        self.step(statehub.IDLE_EVERY + 1)  # the safety-net scan (1.9.x: the rows of the open tasks that are not paused, built after a light build; no build of everything)
        self.assertEqual(self.count("hub.build.full"), before[0])
        self.assertEqual(self.hub.scan_info()["scans"], 1)
        self.assertEqual(self.hub.compare(), [])


    def test_a_task_with_a_held_call_is_looked_at_by_the_clock(self) -> None:
        """Whether the agent still waits for a held call turns with time (its beat, the grace of a fresh call, the entry's age) and the approvals file does not move then: such a task's row
        is built again at the light build. Seen with the hub checker under a replay: the wait of a task with a held call stayed as it was until the next build of everything."""
        rows = self.hub.current()["rows"]
        quiet = [name for name in rows if name not in self.board._clock_names(rows)]  # noqa: SLF001
        self.assertTrue(quiet)
        self.board.approval_seen = {"": "x", quiet[0]: "y"}
        self.assertIn(quiet[0], self.board._clock_names(rows))  # noqa: SLF001
        self.board.approval_seen = None
        self.assertNotIn(quiet[0], self.board._clock_names(rows))  # noqa: SLF001

    def test_a_task_whose_gate_refused_lately_is_looked_at_by_the_clock(self) -> None:
        """The gate's count of refused calls is of the last few minutes: it falls with time while no file moves, so the row is built again at the light build. Seen with the hub checker on a quiet board right after a busy one."""
        rows = self.hub.current()["rows"]
        quiet = [name for name in rows if name not in self.board._clock_names(rows)]  # noqa: SLF001
        self.assertTrue(quiet)
        refused = dict(rows, **{quiet[0]: dict(rows[quiet[0]], agents={"gate": {"n": 2, "minutes": 10}})})
        self.assertIn(quiet[0], self.board._clock_names(refused))  # noqa: SLF001
        none = dict(rows, **{quiet[0]: dict(rows[quiet[0]], agents={"gate": {"n": 0, "minutes": 10}})})
        self.assertNotIn(quiet[0], self.board._clock_names(none))  # noqa: SLF001

def tasks_dir() -> str:
    from core import tasks
    return tasks.TASKS_DIR
