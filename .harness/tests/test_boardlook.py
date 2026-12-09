"""1.9.x: which pages look at the board (`boardlook`), what the stream and `/api/look` tell it, and what that does to a real board's hub: no page, no timers; a told change is built whatever; paused tasks are not
watched or scanned and join again when they are no longer paused; a page that comes makes one scan."""

from __future__ import annotations

import http.client
import json
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest import mock

from taskcase import NAME, TASK
from test_boardserve import ServeCase
from test_boardstream import HubCase

from core import config, meter, tasks
from modules.task import boardlook, boardserve, boardstream, statehub, taskparts


class LooksTests(unittest.TestCase):
    def setUp(self) -> None:
        self.now = [100.0]
        self.came: List[int] = []
        self.looks = boardlook.Looks(clock=lambda: self.now[0], on_view=lambda: self.came.append(1))

    def test_nobody_connected_is_nobody_looking(self) -> None:
        self.assertFalse(self.looks.watching())

    def test_a_stream_in_front_counts_and_one_in_a_background_tab_does_not(self) -> None:
        self.looks.seen("p1", False, stream=True)
        self.assertFalse(self.looks.watching())
        self.assertEqual(self.came, [])
        self.looks.seen("p1", True)  # the person came back to the tab
        self.assertTrue(self.looks.watching())
        self.assertEqual(self.came, [1])
        self.looks.seen("p1", False)
        self.assertFalse(self.looks.watching())

    def test_the_pages_report_every_30_seconds_is_no_new_look_and_no_new_stream(self) -> None:
        self.looks.seen("p1", True, stream=True)
        for _ in range(5):
            self.now[0] += 30.0
            self.assertFalse(self.looks.seen("p1", True))  # `/api/look` with the state it already has (and numbers for the meter)
        self.assertEqual(self.came, [1])
        self.assertEqual(self.looks.pages["p1"]["streams"], 1)
        self.assertTrue(self.looks.watching())

    def test_a_page_that_connects_in_front_asks_for_one_scan_and_says_it_once(self) -> None:
        self.assertTrue(self.looks.seen("p1", True, stream=True))
        self.assertFalse(self.looks.seen("p1", True))  # in front already
        self.assertEqual(self.came, [1])

    def test_two_pages_one_in_the_background_the_board_looks_while_either_is_in_front(self) -> None:
        self.looks.seen("a", True, stream=True)
        self.looks.seen("b", False, stream=True)
        self.looks.seen("a", False)
        self.assertFalse(self.looks.watching())
        self.looks.seen("b", True)
        self.assertTrue(self.looks.watching())

    def test_a_page_that_look_posts_without_a_stream_is_not_connected(self) -> None:
        self.looks.seen("p1", True)
        self.assertFalse(self.looks.watching())

    def test_a_stream_that_ends_is_counted_a_few_seconds_more_then_not_at_all(self) -> None:
        self.looks.seen("p1", True, stream=True)
        self.looks.gone("p1")
        self.assertTrue(self.looks.watching())  # it connects again at once when the protocol asks
        self.now[0] += boardlook.STREAM_GRACE_S + 0.1
        self.assertFalse(self.looks.watching())
        self.assertFalse(self.came[1:])  # and a reconnect inside the grace is no new page

    def test_a_reconnect_inside_the_grace_asks_for_no_second_scan(self) -> None:
        self.looks.seen("p1", True, stream=True)
        self.looks.gone("p1")
        self.looks.seen("p1", True, stream=True)
        self.assertEqual(self.came, [1])

    def test_a_page_that_polls_counts_for_a_while_after_its_last_poll(self) -> None:
        self.looks.seen("p1", True, poll=True)
        self.now[0] += boardlook.POLL_KEEP_S - 1
        self.assertTrue(self.looks.watching())
        self.now[0] += 2
        self.assertFalse(self.looks.watching())

    def test_two_streams_of_one_page_need_both_to_end(self) -> None:
        self.looks.seen("p1", True, stream=True)
        self.looks.seen("p1", True, stream=True)
        self.looks.gone("p1")
        self.now[0] += boardlook.STREAM_GRACE_S + 1
        self.assertTrue(self.looks.watching())
        self.looks.gone("p1")
        self.now[0] += boardlook.STREAM_GRACE_S + 1
        self.assertFalse(self.looks.watching())

    def test_a_late_word_of_a_page_does_not_change_whether_it_is_in_front(self) -> None:
        looks = self.looks
        looks.seen("p", True, stream=True, number=1)
        looks.seen("p", True, number=3)   # the newest word: in front
        looks.seen("p", False, number=2)  # the word before it, arriving late: dropped
        self.assertTrue(looks.watching())
        looks.seen("p", False, number=4)
        self.assertFalse(looks.watching())

    def test_the_names_are_bound_and_a_flood_of_names_cannot_grow_the_memory(self) -> None:
        for number in range(boardlook.MAX_PAGES * 3):
            self.looks.seen("n%d" % number, True, stream=True)
        self.assertLessEqual(len(self.looks.pages), boardlook.MAX_PAGES + 1)
        self.assertEqual(len(boardlook.page_id("x" * 500)), boardlook.NAME_MAX)
        self.assertEqual((boardlook.page_id(5), boardlook.page_id(""), boardlook.page_id("   ")), ("", "", ""))

    def test_a_callback_that_raises_does_not_break_the_page(self) -> None:
        def bad() -> None:
            raise RuntimeError("no")

        self.looks.on_view = bad
        self.assertTrue(self.looks.seen("p1", True, stream=True))

    def test_info(self) -> None:
        self.looks.seen("a", True, stream=True)
        self.looks.seen("b", False, stream=True)
        self.assertEqual(self.looks.info(), {"pages": 2, "in_front": 1, "came": 1})


class WiredCase(HubCase):
    """The fake hub of test_boardstream, and the board that holds it."""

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

    @property
    def board(self) -> Any:
        return self.boards[0]

    def wait_for(self, check: Any, seconds: float = 3.0) -> bool:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if check():
                return True
            time.sleep(0.02)
        return check()


class StreamLookTests(WiredCase):
    def test_the_board_is_wired_to_the_hub(self) -> None:
        self.assertIs(self.hub.looking.__self__, self.board.looks)
        self.assertEqual(self.hub.on_scan_every.__func__, boardserve.Board.scan_every_is)
        self.assertEqual(self.hub.scan_set.__func__, boardserve.Board.scan_names)

    def test_nobody_looks_until_a_page_opens_the_stream_and_not_after_it_closes(self) -> None:
        self.assertFalse(self.board.looks.watching())
        with mock.patch.object(boardlook, "STREAM_GRACE_S", 0.0):
            connection, response = self.open_stream({"topics": ["rows"], "since": 0, "page": "p1", "visible": True})
            self.assertEqual(self.line(response)["t"], "hello")
            self.assertTrue(self.board.looks.watching())
            response.close()
            connection.close()
            self.assertTrue(self.wait_for(lambda: not self.board.looks.watching()))

    def test_a_stream_of_a_page_in_a_background_tab_does_not_count_and_look_brings_it_in_front(self) -> None:
        cookie = self.pair()
        asked: List[int] = []
        self.board.looks.on_view = lambda: asked.append(1)
        connection, response = self.open_stream({"topics": ["rows"], "since": 0, "page": "p1", "visible": False})
        self.assertEqual(self.line(response)["t"], "hello")
        self.assertFalse(self.board.looks.watching())
        status, data, _ = self.request("POST", "/api/look", {"page": "p1", "visible": True}, cookie=cookie)
        self.assertEqual((status, data["ok"]), (200, True))
        self.assertTrue(self.board.looks.watching())
        self.assertEqual(asked, [1])
        self.request("POST", "/api/look", {"page": "p1", "visible": False}, cookie=cookie)
        self.assertFalse(self.board.looks.watching())

    def test_a_stream_that_says_nothing_about_being_in_front_is_in_front(self) -> None:
        connection, response = self.open_stream({"topics": ["rows"], "since": 0})
        self.assertEqual(self.line(response)["t"], "hello")
        self.assertTrue(self.board.looks.watching())

    def test_a_poll_counts_the_page_too(self) -> None:
        cookie = self.pair()
        self.request("POST", "/api/state", {"topics": ["rows"], "since": 0, "page": "p9", "visible": True, "wait": 0}, cookie=cookie)
        self.assertTrue(self.board.looks.watching())

    def test_a_page_without_a_stream_that_says_it_is_here_counts_until_it_hides(self) -> None:
        """1.9.21: the setup page holds no stream. Without its own word no page looked on a copy that is not set up, and the wizard's sign-in button did nothing."""
        cookie = self.pair()
        self.request("POST", "/api/look", {"page": "s1", "visible": True}, cookie=cookie)
        self.assertFalse(self.board.looks.watching(), "a look of a page with no stream and no `here` counts no page, as before")
        self.request("POST", "/api/look", {"page": "s1", "visible": True, "here": True, "n": 1}, cookie=cookie)
        self.assertTrue(self.board.looks.watching())
        self.request("POST", "/api/look", {"page": "s1", "visible": False, "here": True, "n": 2}, cookie=cookie)
        self.assertFalse(self.board.looks.watching())

    def test_look_needs_a_paired_page_and_the_header_and_changes_no_task(self) -> None:
        self.assertEqual(self.request("POST", "/api/look", {"page": "p", "visible": True})[0], 403)
        self.assertFalse(self.board.looks.watching())
        self.hub.touched.clear()
        self.request("POST", "/api/look", {"page": "p", "visible": True}, cookie=self.pair())
        self.assertEqual(self.hub.touched, [])  # a read: the hub is not touched
        self.assertIn("/api/look", boardserve.KNOWN_POST)
        self.assertIn("/api/look", boardserve.READ_ONLY)

    def test_a_flood_of_bad_bodies_is_one_bad_item(self) -> None:
        cookie = self.pair()
        for body in ({"page": 5}, {"page": ["x"], "visible": "no"}, {"visible": None}, {}):
            self.assertEqual(self.request("POST", "/api/look", body, cookie=cookie)[0], 200)

    def test_the_meter_says_where_the_pages_and_the_scan_stand(self) -> None:
        self.hub.scan_info = lambda: {"every_s": 900.0}
        found = self.request("POST", "/api/meter", {}, cookie=self.pair())[1]
        hub = found["hub"]
        self.assertEqual(hub["scan"], {"every_s": 900.0})
        self.assertEqual(set(hub["looks"]), {"pages", "in_front", "came"})


class StubBoard(unittest.TestCase):
    """`open_tasks` and `scan_names` on a stub that carries only what they use."""

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.snap: Any = None
        stub = types.SimpleNamespace(root=self.root, lock=threading.Lock(), surfaces={}, approval_seen=None, hook_touching=False, SLOW_PARTS=boardserve.Board.SLOW_PARTS, row_name=boardserve.Board.row_name)
        stub.hub = types.SimpleNamespace(peek=lambda: self.snap)
        stub.task_is_open = lambda folder: (tasks.read(self.root, folder) or {}).get("status") == "open"
        for name in ("watched", "open_tasks", "surface_of", "scan_names"):
            setattr(stub, name, getattr(boardserve.Board, name).__get__(stub))
        self.board = stub

    def make(self, name: str, data: Dict[str, Any]) -> str:
        folder = f"{tasks.TASKS_DIR}/{name}"
        state = self.root / folder / tasks.STATE_DIR / tasks.STATE_NAME
        state.parent.mkdir(parents=True)
        state.write_text(json.dumps(data), encoding="utf-8")
        return folder

    def row(self, folder: str, **over: Any) -> Dict[str, Any]:
        return dict({"task": folder, "status": "open", "paused_since": "", "session_id": "s"}, **over)

    def test_a_paused_task_is_not_watched_and_one_that_is_not_is(self) -> None:
        a = self.make("alpha", {"status": "open", "session_id": "s1"})
        b = self.make("beta", {"status": "open", "session_id": "s2", "paused": {"since": "2026-11-28T00:00:00+00:00"}})
        self.snap = {"rows": {"alpha": self.row(a, session_id="s1"), "beta": self.row(b, session_id="s2", paused_since="2026-11-28T00:00:00+00:00")}}
        owners = set(self.board.watched().values()) - {""}
        self.assertEqual({value if isinstance(value, str) else value[0] for value in owners}, {"alpha"})
        self.assertEqual([item[1] for item in self.board.open_tasks()], ["alpha"])

    def test_with_no_snapshot_the_disk_says_which_are_paused(self) -> None:
        self.make("alpha", {"status": "open", "session_id": "s1"})
        self.make("beta", {"status": "open", "session_id": "s2", "paused": {"since": "2026-11-28T00:00:00+00:00"}})
        self.assertEqual([item[1] for item in self.board.open_tasks()], ["alpha"])

    def test_a_scan_builds_the_open_tasks_that_are_not_paused_and_not_the_closed_ones(self) -> None:
        a = self.make("alpha", {"status": "open"})
        c = self.make("gamma", {"status": "closed"})
        self.snap = {"rows": {"alpha": self.row(a), "gamma": self.row(c, status="closed")}}
        self.assertEqual(self.board.scan_names(self.snap), {"alpha"})

    def test_a_task_that_rests_is_not_scanned(self) -> None:
        a = self.make("alpha", {"status": "open"})
        b = self.make("beta", {"status": "open"})
        self.snap = {"rows": {"alpha": self.row(a), "beta": self.row(b)}}
        self.board.hub = types.SimpleNamespace(peek=lambda: self.snap, dormant=lambda: frozenset({"beta"}))  # 1.9.2 (P3)
        self.assertEqual(self.board.scan_names(self.snap), {"alpha"})

    def test_a_paused_task_whose_file_still_says_paused_is_left_and_one_that_is_not_any_more_is_built(self) -> None:
        still = self.make("still", {"status": "open", "paused": {"since": "2026-11-28T00:00:00+00:00"}})
        back = self.make("back", {"status": "open", "paused": None})
        shut = self.make("shut", {"status": "closed", "paused": {"since": "2026-11-28T00:00:00+00:00"}})
        gone = f"{tasks.TASKS_DIR}/gone"
        paused = "2026-11-28T00:00:00+00:00"
        self.snap = {"rows": {"still": self.row(still, paused_since=paused), "back": self.row(back, paused_since=paused), "shut": self.row(shut, paused_since=paused), "gone": self.row(gone, paused_since=paused)}}
        self.assertEqual(self.board.scan_names(self.snap), {"back", "shut", "gone"})

    def test_only_the_task_json_of_a_paused_task_is_read(self) -> None:
        still = self.make("still", {"status": "open", "paused": {"since": "2026-11-28T00:00:00+00:00"}})
        self.snap = {"rows": {"still": self.row(still, paused_since="2026-11-28T00:00:00+00:00")}}
        read: List[str] = []
        real = tasks.read

        def spy(root: Any, task: str) -> Any:
            read.append(task)
            return real(root, task)

        with mock.patch.object(tasks, "read", spy):
            self.board.scan_names(self.snap)
        self.assertEqual(read, [still])


class RealHubCase(ServeCase):
    """A real board with the real hub, three tasks. The refresher is stopped and the test steps it; its clock is the test's."""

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
        self.hub._last_scan = self.now[0]  # noqa: SLF001 - the first build was made on the other clock
        self.hub.touch()
        self.step(0.5)
        self.step(statehub.WATCH_EVERY + 0.1)
        self.step(statehub.COALESCE + 0.1)
        self.step(statehub.COALESCE + 0.1)
        self.board.looks.on_view = None  # the tests ask the hub for a scan themselves
        self.page(True)
        self.step(statehub.WAKE_GAP + 1)  # a quiet hub: nothing pending, a scan ended a while ago

    def step(self, seconds: float) -> None:
        self.now[0] += seconds
        self.hub.step()

    def page(self, front: bool) -> None:
        self.board.looks.seen("test", front, stream=not self.board.looks.pages.get("test"))

    def count(self, name: str) -> int:
        for row in meter.snapshot().get("rows", []):
            if row.get("name") == name:
                return int(row.get("n", 0))
        return 0

    def edit(self, name: str, **over: Any) -> None:
        """Change a task.json by hand: no lock, no notice."""
        path = tasks.state_file(self.root, f"{tasks.TASKS_DIR}/{name}")
        data = json.loads(path.read_text(encoding="utf-8"))
        data.update(over)
        path.write_text(json.dumps(data), encoding="utf-8")

    def row(self, name: str) -> Dict[str, Any]:
        return self.hub.current()["rows"][name]


class RealScanTests(RealHubCase):
    def test_a_hand_edit_is_seen_by_the_watch_while_a_page_looks(self) -> None:
        self.edit("job2", title="by hand")
        self.step(statehub.WATCH_SLOW_EVERY + 0.1)  # task.json is looked at slowly while the hook service tells the hub of each call it judges
        self.step(statehub.COALESCE + 0.1)
        self.step(statehub.COALESCE + 0.1)
        self.assertEqual(self.row("job2")["title"], "by hand")

    def test_with_no_page_in_front_a_hand_edit_is_not_seen_and_no_file_is_looked_at(self) -> None:
        self.page(False)
        for _ in range(2):  # what was told before (and built as a change nobody could name after the pause) is built first
            self.step(statehub.BUILD_GAP_MAX + 1)
        paths, builds = self.count("hub.watch.paths"), self.hub.builds()
        self.edit("job2", title="by hand")
        for _ in range(20):
            self.step(600)
        self.assertEqual((self.count("hub.watch.paths"), self.hub.builds()), (paths, builds))
        self.assertNotEqual(self.row("job2")["title"], "by hand")

    def test_the_page_coming_back_builds_once_and_shows_the_edit(self) -> None:
        self.page(False)
        self.edit("job2", title="by hand")
        self.step(600)
        self.page(True)
        self.assertTrue(self.hub.look_again())
        self.step(0.1)
        self.assertEqual(self.row("job2")["title"], "by hand")
        self.assertEqual(self.hub.scan_info()["wakes"], 1)
        self.step(statehub.WATCH_EVERY + 0.1)
        missed = self.count("hub.missed")
        self.assertLessEqual(missed, 2)  # the signatures of before stay while nobody looks: the watch sees the edit too, on its fast and its slow round (a build of that task each)
        self.step(statehub.WATCH_EVERY * 6)
        self.assertEqual(self.count("hub.missed"), missed)  # and never again

    def test_a_notice_is_built_at_once_with_no_page(self) -> None:
        self.page(False)
        self.edit("job2", title="told")
        self.hub.touch("job2")
        self.step(statehub.COALESCE + 0.1)
        self.assertEqual(self.row("job2")["title"], "told")

    def test_the_scan_finds_a_hand_edit_the_watch_missed_and_goes_back_to_fifteen_minutes(self) -> None:
        for _ in range(10):
            self.step(self.hub.scan_info()["every_s"] + 1)
        self.assertEqual(self.hub.scan_info()["every_s"], 1800.0)
        with mock.patch.object(self.hub, "_look_files", lambda now: False):  # the file watch sees nothing (a file it does not watch, or a missed look)
            self.edit(NAME, title="missed by the watch")  # job1: the agent stopped, so no clock rebuilds its row before the scan does
            self.step(self.hub.scan_info()["every_s"] + 1)
        self.assertEqual(self.row(NAME)["title"], "missed by the watch")
        info = self.hub.scan_info()
        self.assertEqual((info["every_s"], info["last_diff"]), (900.0, [NAME]))

    def test_a_paused_task_is_not_watched_and_not_scanned_and_joins_again_when_it_is_not_paused_any_more(self) -> None:
        since = "2026-11-28T00:00:00+00:00"
        self.edit("job2", paused={"since": since})
        self.hub.touch("job2")  # `harness task pause` tells the board
        self.step(statehub.COALESCE + 0.1)
        self.assertEqual(self.row("job2")["paused_since"], since)
        owners = {value if isinstance(value, str) else value[0] for value in self.board.watched().values()}
        self.assertNotIn("job2", owners)
        self.assertIn("job3", owners)
        sets: List[Any] = []
        original = self.hub.scan_set

        def spy(snap: Any) -> Any:
            found = original(snap)
            sets.append(set(found))
            return found

        self.hub.scan_set = spy
        self.step(self.hub.scan_info()["every_s"] + 1)
        self.assertTrue(sets)
        self.assertNotIn("job2", sets[0])  # paused: its task.json was read and left
        self.assertIn("job3", sets[0])
        self.edit("job2", paused=None)  # resumed by hand: nobody told the board
        self.step(self.hub.scan_info()["every_s"] + 1)
        self.assertEqual(self.row("job2")["paused_since"], "")
        self.assertIn("job2", {value if isinstance(value, str) else value[0] for value in self.board.watched().values()})  # it joined the watch

    def test_resume_by_a_notice_marks_the_row_and_joins_the_watch_at_once(self) -> None:
        since = "2026-11-28T00:00:00+00:00"
        self.edit("job2", paused={"since": since})
        self.hub.touch("job2")
        self.step(statehub.COALESCE + 0.1)
        self.edit("job2", paused=None)
        self.hub.touch("job2")  # `harness task resume`, a POST of the board and a judged hook call all do this
        self.step(statehub.COALESCE + 0.1)
        self.assertEqual(self.row("job2")["paused_since"], "")
        self.assertIn("job2", {value if isinstance(value, str) else value[0] for value in self.board.watched().values()})

    def test_the_meter_has_the_scan(self) -> None:
        self.step(self.hub.scan_info()["every_s"] + 1)
        self.assertEqual(self.count("hub.scan"), 1)
        found = self.board.hub_meter()
        self.assertEqual(found["scan"]["scans"], 1)
        self.assertEqual(found["looks"]["in_front"], 1)

    def test_the_insurance_of_the_task_page_follows_the_scan_interval(self) -> None:
        from core import filecache

        self.assertEqual(self.board.part_memo.keep, boardserve.WALK_KEEP_S)
        self.board.scan_every_is(1800.0)
        self.assertEqual(self.board.part_memo.keep, 1800.0)
        self.assertEqual(filecache._keep_s, 1800.0)  # noqa: SLF001
        for _ in range(10):
            self.step(self.hub.scan_info()["every_s"] + 1)
        self.assertEqual((self.board.part_memo.keep, filecache._keep_s), (1800.0, 1800.0))  # noqa: SLF001 - told by the hub when the step changed


class CoreKeepTests(RealHubCase):
    def test_the_core_of_a_task_a_clock_can_change_keeps_two_minutes_and_a_quiet_one_the_scan_interval(self) -> None:
        memo = self.board.part_memo
        quiet = self.row(NAME)
        self.assertFalse(self.board._clock_names({NAME: quiet}))  # noqa: SLF001
        busy = dict(quiet, state="working", active=True)
        self.assertTrue(self.board._clock_names({NAME: busy}))  # noqa: SLF001
        self.assertEqual(memo.keep_for(taskparts.CORE, False, clock=False), memo.keep)
        self.assertEqual(memo.keep_for(taskparts.CORE, False, clock=True), taskparts.PART_KEEP_S)
        self.assertEqual(memo.keep_for("files", True), memo.keep)
        memo.keep = 60.0
        self.assertEqual(memo.keep_for(taskparts.CORE, False, clock=True), 60.0)  # never longer than the interval


if __name__ == "__main__":
    unittest.main()
