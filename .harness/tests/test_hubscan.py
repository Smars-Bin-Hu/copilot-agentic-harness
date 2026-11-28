"""1.9.x: the safety-net scan of the state hub and the rule that its timers run only while a page looks. Injected clock, nothing waits.

The scan is insurance for the three changes nobody tells the board of (a file edited by hand, a hook call a hook process judged itself, a notice not wired). Its interval goes up while it finds nothing
(SCAN_LADDER) and back to the first step at a difference; the file watch, the light build and the scan stop when no page looks; a told change is always built."""

from __future__ import annotations

import os
import tempfile
import unittest
from typing import Any, Dict, List, Optional, Set
from unittest import mock

import support  # noqa: F401  (puts the engine on sys.path)
from core import meter
from modules.task import statehub
from modules.task.statehub import Hub


class Fake:
    def __init__(self) -> None:
        self.now = 1000.0
        self.rows: List[Dict[str, Any]] = [{"name": "a", "stage": "plan", "waited_s": 1, "status": "open"}, {"name": "b", "stage": "run", "waited_s": 2, "status": "open"},
                                           {"name": "c", "stage": "end", "waited_s": 0, "status": "closed"}]
        self.calls = 0
        self.during: Any = None  # called inside a build

    def clock(self) -> float:
        return self.now

    def build(self) -> Dict[str, Any]:
        self.calls += 1
        if self.during is not None:
            self.during()
        return {"as_of": self.now, "hidden": 0, "making": [], "rows": [dict(row, waited_s=int(self.now)) for row in self.rows]}  # the wait and as_of change with every build: time fields only


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.f = Fake()
        self.addCleanup(meter.enable, False)
        quiet = mock.patch.object(statehub, "trouble", lambda what: None)
        quiet.start()
        self.addCleanup(quiet.stop)
        meter.enable(True)

    def count(self, name: str) -> int:
        for row in meter.snapshot().get("rows", []):
            if row.get("name") == name:
                return int(row.get("n", 0))
        return 0

    def hub(self, **kw: Any) -> Hub:
        hub = Hub(self.f.build, clock=self.f.clock, **kw)
        hub.step()
        return hub

    def later(self, hub: Hub, seconds: float) -> None:
        self.f.now += seconds
        hub.step()

    def scan(self, hub: Hub) -> None:
        """Move the clock to the next scan and step."""
        self.later(hub, hub.scan_info()["every_s"] + 1)


class LadderTests(Base):
    def test_the_first_step_is_fifteen_minutes(self) -> None:
        hub = self.hub()
        self.assertEqual((statehub.IDLE_EVERY, hub.scan_info()["every_s"]), (900.0, 900.0))
        calls = self.f.calls
        self.later(hub, 899)
        self.assertEqual(self.f.calls, calls)  # nothing is built by the clock before the interval
        self.later(hub, 2)
        self.assertEqual(self.f.calls, calls + 1)
        self.assertEqual((self.count("hub.scan"), self.count("hub.scan.diff")), (1, 0))

    def test_ten_quiet_scans_give_thirty_minutes_then_five_give_an_hour_then_two_give_two_hours_and_that_stays(self) -> None:
        hub = self.hub()
        seen: List[float] = []
        for _ in range(10 + 5 + 2 + 4):
            self.scan(hub)
            seen.append(hub.scan_info()["every_s"])
        self.assertEqual(seen[:9], [900.0] * 9)
        self.assertEqual(seen[9], 1800.0)  # the tenth quiet scan
        self.assertEqual(seen[10:14], [1800.0] * 4)
        self.assertEqual(seen[14], 3600.0)  # five more
        self.assertEqual(seen[15], 3600.0)
        self.assertEqual(seen[16], 7200.0)  # two more
        self.assertEqual(seen[17:], [7200.0] * 4)  # the cap
        self.assertEqual(self.count("hub.scan.diff"), 0)

    def test_a_difference_sends_it_back_to_fifteen_minutes_and_the_count_starts_again(self) -> None:
        hub = self.hub()
        for _ in range(10):
            self.scan(hub)
        self.assertEqual(hub.scan_info()["every_s"], 1800.0)
        self.f.rows[0]["stage"] = "moved"  # edited by hand: nobody told the hub
        self.scan(hub)
        info = hub.scan_info()
        self.assertEqual((info["every_s"], info["quiet"], info["diffs"], info["last_diff"]), (900.0, 0, 1, ["a"]))
        self.assertEqual(hub.current()["rows"]["a"]["stage"], "moved")
        for _ in range(9):
            self.scan(hub)
        self.assertEqual(hub.scan_info()["every_s"], 900.0)
        self.scan(hub)
        self.assertEqual(hub.scan_info()["every_s"], 1800.0)

    def test_the_new_interval_is_told_to_the_board(self) -> None:
        hub = self.hub()
        told: List[float] = []
        hub.on_scan_every = told.append
        for _ in range(10):
            self.scan(hub)
        self.f.rows[1]["stage"] = "x"
        self.scan(hub)
        self.assertEqual(told, [1800.0, 900.0])

    def test_a_failed_scan_is_tried_again_and_counts_nothing(self) -> None:
        hub = self.hub()
        self.later(hub, 901)
        before = hub.scan_info()["scans"]
        self.f.during = lambda: (_ for _ in ()).throw(RuntimeError("boom"))
        self.later(hub, 901)
        self.assertEqual(hub.scan_info()["scans"], before)
        self.f.during = None
        self.later(hub, statehub.RETRY_EVERY + 0.1)
        self.assertEqual(hub.scan_info()["scans"], before + 1)


class DifferenceTests(Base):
    def test_a_clock_only_change_is_no_difference(self) -> None:
        hub = self.hub()
        self.scan(hub)
        self.assertEqual((hub.scan_info()["diffs"], hub.scan_info()["quiet"]), (0, 1))  # as_of and waited_s changed with every build

    def test_a_row_a_notice_marked_before_the_scan_is_no_difference(self) -> None:
        hub = self.hub()
        self.f.rows[0]["stage"] = "told"
        hub.touch("a")  # the change was told: it is built at once, so the scan finds nothing left
        self.later(hub, statehub.COALESCE + 0.1)
        self.assertEqual(hub.current()["rows"]["a"]["stage"], "told")
        self.scan(hub)
        self.assertEqual(hub.scan_info()["diffs"], 0)

    def test_a_mark_that_comes_while_the_scan_builds_is_no_difference(self) -> None:
        hub = self.hub()
        box = {"done": False}

        def during() -> None:
            if not box["done"]:
                box["done"] = True
                self.f.rows[0]["stage"] = "moved while building"
                hub.touch("a")

        self.f.during = during
        self.scan(hub)
        self.assertEqual((hub.scan_info()["diffs"], hub.scan_info()["quiet"]), (0, 1))

    def test_something_nobody_could_name_makes_every_row_marked(self) -> None:
        hub = self.hub()
        self.f.rows[0]["stage"] = "moved"

        def during() -> None:
            hub.touch()  # a notice naming no task

        self.f.during = during
        self.scan(hub)
        self.assertEqual(hub.scan_info()["diffs"], 0)

    def test_a_task_that_appears_or_goes_by_hand_is_a_difference(self) -> None:
        hub = self.hub()
        self.f.rows.append({"name": "d", "stage": "new", "waited_s": 0, "status": "open"})
        self.scan(hub)
        self.assertEqual(hub.scan_info()["last_diff"], ["d"])
        self.f.rows.pop()
        self.scan(hub)
        self.assertEqual((hub.scan_info()["diffs"], hub.scan_info()["last_diff"]), (2, ["d"]))

    def test_the_scan_is_metered(self) -> None:
        hub = self.hub()
        self.scan(hub)
        self.f.rows[0]["stage"] = "x"
        self.scan(hub)
        self.assertEqual((self.count("hub.scan"), self.count("hub.scan.diff"), self.count("hub.scan.wake")), (2, 1, 0))


class PartScanTests(Base):
    """With `part` and `scan_set` the scan builds only the rows of the set (open, not paused) and counts differences among those."""

    def setUp(self) -> None:
        super().setUp()
        self.parts: List[Any] = []
        self.chosen: Optional[Set[str]] = {"a", "b"}
        self.hand: Dict[str, Dict[str, Any]] = {}  # row name -> what a build of that row gives instead of the held row (a hand edit)

    def part(self, names: Any, tick: bool, snap: Dict[str, Any], aux: Any) -> Any:
        self.parts.append((set(names), tick))
        rows = [dict(row, **self.hand.get(row["name"], {})) if row["name"] in names else dict(row) for row in snap["rows"].values()]
        return {"as_of": self.f.now, "hidden": 0, "making": [], "rows": rows, "_aux": {"computed": len(names)}}

    def make(self) -> Hub:
        hub = Hub(lambda: dict(self.f.build(), _aux={"full": True}), clock=self.f.clock)
        hub.part = self.part
        hub.scan_set = lambda snap: set(self.chosen) if self.chosen is not None else None
        hub.step()
        return hub

    def test_the_scan_builds_the_rows_of_the_set_after_a_light_build_and_not_the_others(self) -> None:
        hub = self.make()
        full = self.count("hub.build.full")
        self.scan(hub)
        self.assertEqual([item for item in self.parts if item[0]], [({"a", "b"}, True)])  # the closed row `c` is not built
        self.assertEqual(self.parts[0], (set(), True))  # the light build comes first
        self.assertEqual(self.count("hub.build.full"), full)

    def test_a_row_of_the_set_that_changed_by_hand_is_a_difference_and_one_outside_it_is_not(self) -> None:
        hub = self.make()
        self.hand = {"a": {"stage": "edited"}, "c": {"stage": "edited"}}
        self.scan(hub)
        self.assertEqual((hub.scan_info()["last_diff"], hub.current()["rows"]["a"]["stage"]), (["a"], "edited"))
        self.assertEqual(hub.current()["rows"]["c"]["stage"], "end")  # never built

    def test_no_set_means_a_build_of_everything(self) -> None:
        hub = self.make()
        self.chosen = None
        full = self.count("hub.build.full")
        self.f.rows[2]["stage"] = "closed one moved"
        self.scan(hub)
        self.assertEqual(self.count("hub.build.full"), full + 1)
        self.assertEqual(hub.scan_info()["last_diff"], ["c"])

    def test_a_part_that_gives_nothing_falls_back_to_everything_and_only_the_set_counts(self) -> None:
        hub = self.make()
        self.parts.clear()
        original = self.part
        hub.part = lambda *args: None
        self.f.rows[2]["stage"] = "closed one moved"
        self.f.rows[0]["stage"] = "open one moved"
        self.f.now += hub.scan_info()["every_s"] + 1
        hub._last_try = self.f.now  # noqa: SLF001 - a periodic light build ran a moment ago: the scan's own light step is the one that falls back
        hub.step()
        self.assertEqual(hub.scan_info()["last_diff"], ["a"])
        hub.part = original


class LookingTests(Base):
    """No page looks: no file watch, no light build, no scan. A told change (touch, mark) is built at once whatever."""

    def setUp(self) -> None:
        super().setUp()
        self.front = [True]
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "t.json")
        self.write("1")

    def write(self, text: str) -> None:
        with open(self.path, "w") as handle:
            handle.write(text)

    def make(self, **kw: Any) -> Hub:
        hub = Hub(self.f.build, watch=lambda: {self.path: "a"}, clock=self.f.clock, **kw)
        hub.looking = lambda: self.front[0]
        hub.step()
        return hub

    def test_with_no_page_nothing_is_built_by_a_clock_and_no_file_is_looked_at(self) -> None:
        hub = self.make()
        self.front[0] = False
        before_paths, calls = self.count("hub.watch.paths"), self.f.calls
        for _ in range(40):
            self.later(hub, 3600)  # forty hours
        self.assertEqual((self.count("hub.watch.paths"), self.f.calls, hub.scan_info()["scans"]), (before_paths, calls, 0))

    def test_a_file_edited_while_no_page_looks_is_not_seen_then_and_is_built_once_the_page_is_back(self) -> None:
        hub = self.make()
        self.front[0] = False
        self.f.rows[0]["stage"] = "by hand"
        self.write("22222")
        self.later(hub, 100)
        self.assertEqual(hub.current()["rows"]["a"]["stage"], "plan")
        self.front[0] = True
        self.assertTrue(hub.look_again())
        self.later(hub, 0.1)
        self.assertEqual(hub.current()["rows"]["a"]["stage"], "by hand")
        self.later(hub, statehub.WATCH_EVERY + 0.1)
        self.assertLessEqual(self.count("hub.missed"), 1)  # the signatures of before stay while nobody looks: the watch sees the edit too (one build), never again after

    def test_a_short_absence_right_after_a_scan_still_scans_when_the_page_is_back(self) -> None:
        # the breaker's case: a scan has just ended, the page hides a second, an edit nobody tells the board of comes, the page is back: it must not wait for the next scan of the ladder
        hub = self.make()  # its first build counts as a scan that just ended
        self.later(hub, 0.1)
        self.front[0] = False
        self.later(hub, 0.25)  # the refresher sees nobody looks (it steps every MARKS_EVERY)
        self.later(hub, statehub.AWAY_MIN + 1)
        self.f.rows[0]["stage"] = "edited while away"  # no file of the watch moved: only a scan finds it
        self.front[0] = True
        self.assertTrue(hub.look_again())
        self.later(hub, 0.1)
        self.assertEqual(hub.current()["rows"]["a"]["stage"], "edited while away")

    def test_switching_tabs_quickly_right_after_a_scan_makes_no_storm_of_scans(self) -> None:
        # round 2 of the breaker: every return scanned, so alt-tabbing scanned at every switch
        hub = self.make()  # its first build counts as a scan that just ended
        self.later(hub, 0.1)
        asked = 0
        for _ in range(10):
            self.front[0] = False
            self.later(hub, 0.3)
            self.front[0] = True
            asked += hub.look_again()
            self.later(hub, 0.1)
        self.assertEqual(asked, 0)

    def test_a_page_coming_while_another_looked_all_the_time_does_not_scan_again_at_once(self) -> None:
        hub = self.make()  # its first build counts as a scan that just ended
        self.later(hub, 0.1)
        self.assertFalse(hub.look_again())  # nobody was away and a scan just ended: the second page is shown what the first one sees

    def test_a_touch_is_built_with_no_page(self) -> None:
        hub = self.make()
        self.front[0] = False
        self.f.rows[0]["stage"] = "told"
        hub.touch("a")
        self.later(hub, statehub.COALESCE + 0.1)
        self.assertEqual(hub.current()["rows"]["a"]["stage"], "told")

    def test_a_mark_is_built_with_no_page(self) -> None:
        box = [1]
        hub = Hub(self.f.build, marks=lambda: box[0], clock=self.f.clock)
        hub.looking = lambda: False
        hub.step()
        box[0] = 2
        self.f.rows[0]["stage"] = "marked"
        self.later(hub, statehub.MARKS_EVERY + 0.1)
        self.later(hub, statehub.COALESCE + 0.1)
        self.assertEqual(hub.current()["rows"]["a"]["stage"], "marked")

    def test_the_light_build_stops_with_no_page(self) -> None:
        parts: List[Any] = []

        def part(names: Any, tick: bool, snap: Dict[str, Any], aux: Any) -> Any:
            parts.append((set(names), tick))
            return {"as_of": 0, "hidden": 0, "making": [], "rows": list(snap["rows"].values()), "_aux": {"computed": 0}}

        hub = Hub(lambda: dict(self.f.build(), _aux={"x": 1}), clock=self.f.clock)
        hub.part = part
        hub.looking = lambda: self.front[0]
        hub.step()
        self.later(hub, statehub.LIGHT_EVERY + 1)
        self.assertEqual(len(parts), 1)
        self.front[0] = False
        for _ in range(10):
            self.later(hub, statehub.LIGHT_EVERY + 1)
        self.assertEqual(len(parts), 1)
        hub.touch("a")  # a told change: its row is built, and the clock is not looked at for it
        self.later(hub, statehub.COALESCE + 0.1)
        self.assertEqual(parts[-1], ({"a"}, False))

    def test_the_hub_sleeps_long_with_no_page_and_not_at_all_when_a_page_comes(self) -> None:
        hub = self.make()
        self.f.now += 100
        self.front[0] = False
        self.assertGreaterEqual(hub.step(), statehub.IDLE_SLEEP - 1)
        self.front[0] = True
        self.assertTrue(hub.look_again())
        self.assertEqual(hub.step() <= statehub.WATCH_EVERY, True)

    def test_a_page_that_comes_makes_one_scan_and_many_calls_make_one(self) -> None:
        hub = self.make()
        self.front[0] = False
        self.later(hub, 5000)
        self.front[0] = True
        calls = self.f.calls
        self.assertTrue(hub.look_again())
        self.assertFalse(hub.look_again())  # a second page at once: the same request
        self.later(hub, 0.1)
        self.assertEqual((self.f.calls, hub.scan_info()["wakes"]), (calls + 1, 1))
        self.assertFalse(hub.look_again())  # a scan ended a moment ago
        self.later(hub, 0.1)
        self.assertEqual(self.f.calls, calls + 1)
        self.f.now += statehub.WAKE_GAP + 1
        self.assertTrue(hub.look_again())  # the person left and came back later
        hub.step()
        self.assertEqual(hub.scan_info()["wakes"], 2)

    def test_a_scan_a_page_asked_for_that_finds_a_difference_goes_back_to_fifteen_minutes_and_a_quiet_one_does_not_count(self) -> None:
        hub = self.make()
        for _ in range(10):
            self.scan(hub)
        self.assertEqual(hub.scan_info()["every_s"], 1800.0)
        self.f.now += 20
        hub.look_again()
        hub.step()
        info = hub.scan_info()
        self.assertEqual((info["every_s"], info["quiet"], info["wakes"]), (1800.0, 0, 1))  # quiet: not counted towards the next step
        self.f.now += 20
        self.f.rows[0]["stage"] = "moved"
        hub.look_again()
        hub.step()
        self.assertEqual((hub.scan_info()["every_s"], hub.scan_info()["diffs"]), (900.0, 1))

    def test_a_page_that_comes_drops_what_the_board_kept_of_the_task_folders(self) -> None:
        hub = self.make()
        told: List[str] = []
        hub.on_touch = told.append
        self.front[0] = False
        self.later(hub, 100)
        self.front[0] = True
        hub.look_again()
        hub.step()
        self.assertIn("", told)

    def test_the_scan_is_in_step_with_the_ladder_after_a_wake(self) -> None:
        hub = self.make()
        self.f.now += 20
        hub.look_again()
        hub.step()
        calls = self.f.calls
        self.later(hub, 899)
        self.assertEqual(self.f.calls, calls)  # the timer counts from the scan the wake made


if __name__ == "__main__":
    unittest.main()
