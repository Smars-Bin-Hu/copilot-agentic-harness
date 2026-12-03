"""1.9.x: the state hub (modules/task/statehub.py): numbered events, row versions, the clock and the wait driven by the test."""

from __future__ import annotations

import contextlib
import io
import datetime
import os
import tempfile
import threading
import time
import unittest
from typing import Any, Dict, List
from unittest import mock

import support  # noqa: F401  (puts the engine on sys.path)
from core import meter
from modules.task import statehub
from modules.task.statehub import Hub


class Fake:
    """A build that gives what the test set, and counts its calls; a clock the test moves."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.rows: List[Dict[str, Any]] = [{"name": "a", "stage": "plan", "waited_s": 1}, {"name": "b", "stage": "run", "waited_s": 2}]
        self.extra: Dict[str, Any] = {"as_of": 1, "hidden": 0, "making": []}
        self.calls = 0
        self.fail = False

    def clock(self) -> float:
        return self.now

    def build(self) -> Dict[str, Any]:
        self.calls += 1
        if self.fail:
            raise RuntimeError("boom")
        return dict(self.extra, rows=[dict(row) for row in self.rows])

    def hub(self, **kw: Any) -> Hub:
        hub = Hub(self.build, clock=self.clock, **kw)
        hub.step()
        return hub


class HubTests(unittest.TestCase):
    def setUp(self) -> None:
        self.f = Fake()
        self.addCleanup(meter.enable, False)
        quiet = mock.patch.object(statehub, "trouble", lambda what: None)  # the builds that raise on purpose print a traceback
        quiet.start()
        self.addCleanup(quiet.stop)
        meter.enable(True)

    def count(self, name: str) -> int:
        for row in meter.snapshot().get("rows", []):
            if row.get("name") == name:
                return int(row.get("n", 0))
        return 0

    def settle(self, hub: Hub, touched: bool = True) -> None:
        if touched:
            hub.touch()
        self.f.now += statehub.COALESCE + 0.01
        hub.step()

    def test_first_snapshot_is_seq_zero_with_v_one(self) -> None:
        hub = self.f.hub()
        snap = hub.current()
        self.assertEqual(snap["seq"], 0)
        self.assertEqual(snap["order"], ["a", "b"])
        self.assertEqual(snap["rows"]["a"]["v"], 1)
        self.assertEqual(snap["epoch"], hub.epoch)

    def test_current_builds_once_when_there_is_none(self) -> None:
        hub = Hub(self.f.build, clock=self.f.clock)
        hub.current()
        hub.current()
        self.assertEqual(self.f.calls, 1)

    def test_unchanged_row_gives_no_event_and_keeps_v(self) -> None:
        hub = self.f.hub()
        self.settle(hub)
        self.assertEqual(hub.current()["seq"], 0)
        self.assertEqual(hub.since(0, hub.epoch), [])

    def test_changed_row_gets_v_plus_one_and_one_event_seq_up_by_one(self) -> None:
        hub = self.f.hub()
        seqs = []
        for stage in ("x", "y", "z"):
            self.f.rows[0]["stage"] = stage
            self.settle(hub)
            seqs.append(hub.current()["seq"])
        self.assertEqual(seqs, [1, 2, 3])
        snap = hub.current()
        self.assertEqual(snap["rows"]["a"]["v"], 4)
        self.assertEqual(snap["rows"]["b"]["v"], 1)
        events = hub.since(0, hub.epoch)
        self.assertEqual([e["seq"] for e in events], [1, 2, 3])
        self.assertEqual(list(events[0]["put"]), ["a"])
        self.assertEqual(events[0]["put"]["a"]["v"], 2)
        self.assertEqual(events[0]["topic"], "rows")
        self.assertNotIn("del", events[0])
        self.assertNotIn("order", events[0])

    def test_removed_row_is_in_del_and_new_row_in_put(self) -> None:
        hub = self.f.hub()
        self.f.rows = [{"name": "b", "stage": "run", "waited_s": 2}, {"name": "c", "stage": "new"}]
        self.settle(hub)
        event = hub.since(0, hub.epoch)[0]
        self.assertEqual(event["del"], ["a"])
        self.assertEqual(list(event["put"]), ["c"])
        self.assertEqual(event["order"], ["b", "c"])
        self.assertNotIn("a", hub.current()["rows"])

    def test_changed_order_is_in_order(self) -> None:
        hub = self.f.hub()
        self.f.rows.reverse()
        self.settle(hub)
        event = hub.since(0, hub.epoch)[0]
        self.assertEqual(event["order"], ["b", "a"])
        self.assertNotIn("put", event)
        self.assertEqual(hub.current()["rows"]["a"]["v"], 1)

    def test_extra_only_has_changed_keys(self) -> None:
        hub = self.f.hub()
        self.f.extra["hidden"] = 5
        self.settle(hub)
        self.assertEqual(hub.since(0, hub.epoch)[0]["extra"], {"hidden": 5})

    def test_time_fields_only_are_sent_at_most_every_time_every_and_keep_v(self) -> None:
        hub = self.f.hub()
        self.f.rows[0]["waited_s"] = 50
        self.f.extra["as_of"] = 2
        self.settle(hub)
        self.assertEqual(hub.current()["seq"], 0)
        self.f.now += statehub.TIME_EVERY
        hub.touch()
        self.settle(hub, touched=False)
        snap = hub.current()
        self.assertEqual(snap["seq"], 1)
        self.assertEqual(snap["rows"]["a"]["waited_s"], 50)
        self.assertEqual(snap["rows"]["a"]["v"], 1)
        event = hub.since(0, hub.epoch)[0]
        self.assertEqual(event["put"]["a"]["v"], 1)
        self.assertEqual(event["extra"], {"as_of": 2})
        self.f.rows[0]["waited_s"] = 51
        self.settle(hub)
        self.assertEqual(hub.current()["seq"], 1)

    def test_nested_time_field_keeps_v_and_is_held_back_other_nested_key_raises_v(self) -> None:
        self.f.rows[0]["brief"] = {"waiting_s": 1, "note": "x"}
        hub = self.f.hub()
        self.f.rows[0]["brief"] = {"waiting_s": 40, "note": "x"}
        self.settle(hub)
        self.assertEqual(hub.current()["seq"], 0)
        self.assertEqual(hub.current()["rows"]["a"]["v"], 1)
        self.f.rows[0]["brief"] = {"waiting_s": 41, "note": "y"}
        self.settle(hub)
        self.assertEqual(hub.current()["rows"]["a"]["v"], 2)
        self.assertEqual(hub.current()["seq"], 1)
        self.f.rows[0]["brief"] = {"waiting_s": 90, "note": "y"}
        self.f.now += statehub.TIME_EVERY
        self.settle(hub)
        snap = hub.current()
        self.assertEqual((snap["seq"], snap["rows"]["a"]["v"], snap["rows"]["a"]["brief"]["waiting_s"]), (2, 2, 90))

    def test_compare_names_the_nested_path_and_ignores_nested_time_field(self) -> None:
        self.f.rows[0]["brief"] = {"waiting_s": 1, "note": "x"}
        hub = self.f.hub()
        self.f.rows[0]["brief"] = {"waiting_s": 77, "note": "x"}
        self.assertEqual(hub.compare(), [])
        self.f.rows[0]["brief"] = {"waiting_s": 77, "note": "y"}
        self.assertEqual(hub.compare(), [{"task": "a", "field": "brief.note"}])

    def test_changed_mark_gives_one_build_unchanged_none_raising_is_skipped(self) -> None:
        mark = [1]
        hub = Hub(self.f.build, marks=lambda: mark[0], clock=self.f.clock)
        hub.step()
        before, marks = self.f.calls, self.count("hub.marks")
        for _ in range(20):  # nothing changed: no build in a long time (under IDLE_EVERY)
            self.f.now += statehub.MARKS_EVERY
            hub.step()
        self.assertEqual((self.f.calls, self.count("hub.marks")), (before, marks))
        mark[0] = 2
        self.f.rows[0]["stage"] = "from memory"
        waited = 0.0
        while self.f.calls == before and waited < 2:
            self.f.now += 0.05
            waited += 0.05
            hub.step()
        self.assertLessEqual(waited, statehub.MARKS_EVERY + statehub.COALESCE + 0.11)
        self.assertEqual(self.f.calls, before + 1)
        self.assertEqual(self.count("hub.marks"), marks + 1)
        self.assertEqual(hub.current()["rows"]["a"]["stage"], "from memory")
        for _ in range(10):
            self.f.now += statehub.MARKS_EVERY
            hub.step()
        self.assertEqual(self.f.calls, before + 1)

        def bad() -> Any:
            raise OSError("x")

        hub2 = Hub(self.f.build, marks=bad, clock=self.f.clock)
        hub2.step()
        self.f.now += 1
        hub2.step()
        self.assertEqual(hub2.current()["seq"], 0)

    def test_answer_carries_epoch_and_seq_of_its_own_snapshot(self) -> None:
        hub = self.f.hub()
        first = hub.answer()
        self.assertEqual((first["epoch"], first["seq"]), (hub.epoch, 0))
        stop = threading.Event()
        bad: List[Any] = []

        def read() -> None:
            while not stop.is_set():
                got = hub.answer()
                stage = got["rows"][0]["stage"]
                want = "plan" if got["seq"] == 0 else "s%d" % got["seq"]
                if stage != want:
                    bad.append((got["seq"], stage))

        thread = threading.Thread(target=read)
        thread.start()
        for i in range(1, 200):
            self.f.rows[0]["stage"] = "s%d" % i
            self.settle(hub)
        stop.set()
        thread.join(5)
        self.assertEqual(bad, [])

    def build_taking(self, seconds: float) -> None:
        if not hasattr(self, "_plain"):
            self._plain = self.f.build
        plain = self._plain

        def build() -> Dict[str, Any]:
            self.f.now += seconds
            return plain()

        self.f.build = build  # type: ignore[method-assign]

    def test_next_build_waits_as_long_as_the_last_took(self) -> None:
        hub = Hub(lambda: self.f.build(), clock=self.f.clock)
        hub.step()
        self.build_taking(1.0)
        self.f.rows[0]["stage"] = "x"
        hub.touch()
        self.f.now += statehub.COALESCE
        hub.step()  # a build of 1 s
        ended = self.f.now
        calls = self.f.calls
        for _ in range(100):
            hub.touch()
        while self.f.now < ended + 0.99:
            self.f.now += 0.01
            hub.touch()
            hub.step()
        self.assertEqual(self.f.calls, calls)
        self.f.now = ended + 1.0
        hub.step()
        self.assertEqual(self.f.calls, calls + 1)

    def test_gap_is_capped_and_a_quick_build_waits_only_coalesce(self) -> None:
        hub = Hub(lambda: self.f.build(), clock=self.f.clock)
        hub.step()
        self.build_taking(30.0)
        hub.touch()
        self.f.now += statehub.COALESCE
        hub.step()
        ended, calls = self.f.now, self.f.calls
        hub.touch()
        self.f.now = ended + statehub.BUILD_GAP_MAX - 0.01
        hub.step()
        self.assertEqual(self.f.calls, calls)
        self.f.now = ended + statehub.BUILD_GAP_MAX
        hub.step()
        self.assertEqual(self.f.calls, calls + 1)
        self.build_taking(0.05)
        hub.touch()
        self.f.now += statehub.BUILD_GAP_MAX + 1
        hub.step()  # a quick build ...
        ended, calls = self.f.now, self.f.calls
        hub.touch()
        self.f.now = ended + statehub.COALESCE - 0.01
        hub.step()
        self.assertEqual(self.f.calls, calls)
        self.f.now = ended + statehub.COALESCE
        hub.step()
        self.assertEqual(self.f.calls, calls + 1)

    def test_real_change_does_not_send_time_only_rows_early(self) -> None:
        hub = self.f.hub()
        self.f.rows[0]["waited_s"] = 9
        self.f.rows[1]["stage"] = "done"
        self.settle(hub)
        event = hub.since(0, hub.epoch)[0]
        self.assertEqual(list(event["put"]), ["b"])

    def test_many_touches_within_coalesce_give_one_build(self) -> None:
        hub = self.f.hub()
        before = self.f.calls
        for _ in range(20):
            hub.touch()
            self.f.now += 0.005
            hub.step()
        self.assertEqual(self.f.calls, before)
        self.f.now += statehub.COALESCE
        hub.step()
        self.assertEqual(self.f.calls, before + 1)
        hub.step()
        self.assertEqual(self.f.calls, before + 1)

    def test_no_touch_gives_a_build_every_idle_every(self) -> None:
        hub = self.f.hub()
        before = self.f.calls
        self.f.now += statehub.IDLE_EVERY - 1
        hub.step()
        self.assertEqual(self.f.calls, before)
        self.f.now += 1.5
        hub.step()
        self.assertEqual(self.f.calls, before + 1)

    def test_watched_file_that_changed_gives_a_build_and_counts_missed(self) -> None:
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, "task.json")
        with open(path, "w") as handle:
            handle.write("1")
        hub = self.f.hub(watch=lambda: [path])
        before = self.f.calls
        missed = self.count("hub.missed")
        self.f.now += statehub.WATCH_EVERY + 0.1
        hub.step()
        self.assertEqual(self.f.calls, before)  # nothing changed
        with open(path, "w") as handle:
            handle.write("22")
        self.f.now += statehub.WATCH_EVERY + 0.1
        hub.step()
        self.assertEqual(self.f.calls, before + 1)
        self.assertEqual(self.count("hub.missed"), missed + 1)

    def test_whoever_asked_is_told_of_each_touch_and_of_a_watched_file_that_moved(self) -> None:
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, "task.json")
        with open(path, "w") as handle:
            handle.write("1")
        hub = self.f.hub(watch=lambda: [path])
        told: List[str] = []
        hub.on_touch = told.append
        hub.touch("job1", "files")
        hub.touch()
        self.assertEqual(told, ["job1", ""])
        hub.touch("job1", walk=False)  # a read-only call: marked, the board is not told to drop what it kept
        self.assertEqual(told, ["job1", ""])
        self.assertTrue(hub.mark("job1") > 0)
        self.settle(hub, touched=False)
        del told[:]
        with open(path, "w") as handle:
            handle.write("22")
        self.f.now += statehub.WATCH_EVERY + 0.1
        hub.step()
        self.assertEqual(told, [""])  # nobody said which task: everything
        del told[:]
        hub.compare()
        self.assertEqual(told, [""])  # a build from the start is a build from the files

    def test_a_listener_that_raises_does_not_stop_a_touch(self) -> None:
        hub = self.f.hub()

        def bad(task: str) -> None:
            raise RuntimeError("x")

        hub.on_touch = bad
        before = hub.current()["seq"]
        self.f.rows[0]["stage"] = "run"
        self.settle(hub)
        self.assertGreater(hub.current()["seq"], before)

    def test_change_with_a_touch_is_not_missed(self) -> None:
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, "task.json")
        with open(path, "w") as handle:
            handle.write("1")
        hub = self.f.hub(watch=lambda: [path])
        missed = self.count("hub.missed")
        with open(path, "w") as handle:
            handle.write("22")
        hub.touch()
        self.f.now += statehub.WATCH_EVERY + 0.1
        hub.step()
        self.assertEqual(self.count("hub.missed"), missed)

    def test_watch_that_raises_or_none_is_fine(self) -> None:
        def bad() -> Any:
            raise OSError("x")

        for watch in (bad, lambda: None):
            hub = Fake().hub(watch=watch)
            hub.step()

    def test_since_none_for_other_epoch_or_too_old_and_empty_when_none(self) -> None:
        hub = self.f.hub()
        self.assertEqual(hub.since(0, hub.epoch), [])
        self.assertIsNone(hub.since(0, "other"))
        self.assertIsNone(hub.since(5, hub.epoch))
        for i in range(statehub.KEEP_EVENTS + 5):
            self.f.rows[0]["stage"] = "s%d" % i
            self.settle(hub)
        seq = hub.current()["seq"]
        self.assertEqual(seq, statehub.KEEP_EVENTS + 5)
        self.assertIsNone(hub.since(0, hub.epoch))
        self.assertEqual(len(hub.since(5, hub.epoch)), statehub.KEEP_EVENTS)
        self.assertEqual([e["seq"] for e in hub.since(seq - 2, hub.epoch)], [seq - 1, seq])
        self.assertEqual(hub.since(seq, hub.epoch), [])

    def test_wait_true_when_newer_false_at_timeout(self) -> None:
        hub = self.f.hub()
        self.assertFalse(hub.wait(0, 0.02))
        self.f.rows[0]["stage"] = "x"
        self.settle(hub)
        self.assertTrue(hub.wait(0, 5))
        self.assertFalse(hub.wait(1, 0.02))

    def test_wait_wakes_when_the_refresher_publishes(self) -> None:
        hub = self.f.hub()
        result: List[bool] = []
        thread = threading.Thread(target=lambda: result.append(hub.wait(0, 5)))
        thread.start()
        self.f.rows[0]["stage"] = "x"
        self.settle(hub)
        thread.join(5)
        self.assertEqual(result, [True])

    def test_build_that_raises_keeps_the_last_snapshot_and_is_tried_again(self) -> None:
        hub = self.f.hub()
        self.f.fail = True
        self.f.rows[0]["stage"] = "x"
        self.settle(hub)
        self.assertEqual(hub.current()["rows"]["a"]["stage"], "plan")
        calls = self.f.calls
        self.f.now += 0.5
        hub.step()
        self.assertEqual(self.f.calls, calls)  # waits RETRY_EVERY
        self.f.fail = False
        self.f.now += statehub.RETRY_EVERY
        hub.step()
        self.assertEqual(hub.current()["rows"]["a"]["stage"], "x")
        self.assertEqual(hub.current()["seq"], 1)

    def test_first_build_that_raises_reaches_the_caller(self) -> None:
        self.f.fail = True
        hub = Hub(self.f.build, clock=self.f.clock)
        with self.assertRaises(RuntimeError):
            hub.current()

    def test_answer_equals_build_with_v_on_each_row(self) -> None:
        hub = self.f.hub()
        self.f.rows[0]["stage"] = "x"
        self.settle(hub)
        built = self.f.build()
        answer = hub.answer()
        self.assertEqual([r["name"] for r in answer["rows"]], [r["name"] for r in built["rows"]])
        for got, want in zip(answer["rows"], built["rows"]):
            self.assertEqual({k: v for k, v in got.items() if k != "v"}, want)
            self.assertIn("v", got)
        self.assertEqual({k: v for k, v in answer.items() if k not in ("rows", "epoch", "seq")}, {k: v for k, v in built.items() if k != "rows"})
        answer["rows"][0]["stage"] = "changed by a caller"
        self.assertEqual(hub.current()["rows"]["a"]["stage"], "x")

    def test_compare_lists_a_field_that_differs_and_ignores_time_fields(self) -> None:
        hub = self.f.hub()
        self.assertEqual(hub.compare(), [])
        self.f.rows[0]["waited_s"] = 99
        self.f.extra["as_of"] = 7
        self.assertEqual(hub.compare(), [])
        self.f.rows[1]["stage"] = "other"
        self.assertEqual(hub.compare(), [{"task": "b", "field": "stage"}])

    def test_readers_never_see_half_a_snapshot(self) -> None:
        hub = Hub(lambda: {"rows": [{"name": "r%d" % i, "n": self.f.now} for i in range(30)], "hidden": self.f.now}, clock=self.f.clock)
        hub.step()
        stop = threading.Event()
        bad: List[str] = []

        def read() -> None:
            while not stop.is_set():
                snap = hub.current()
                values = {row["n"] for row in snap["rows"].values()}
                if len(values) != 1 or snap["extra"]["hidden"] not in values or len(snap["order"]) != 30:
                    bad.append("half")
                answer = hub.answer()
                if len({row["n"] for row in answer["rows"]}) != 1:
                    bad.append("half answer")

        readers = [threading.Thread(target=read) for _ in range(2)]
        for thread in readers:
            thread.start()
        for _ in range(300):
            self.f.now += 1.0
            hub.touch()
            self.f.now += statehub.COALESCE
            hub.step()
        stop.set()
        for thread in readers:
            thread.join(5)
        self.assertEqual(bad, [])
        self.assertEqual(hub.current()["seq"], 300)

    def test_thread_starts_builds_on_touch_and_stops(self) -> None:
        hub = Hub(self.f.build)
        hub.current()
        hub.start()
        self.addCleanup(hub.stop)
        self.f.rows[0]["stage"] = "t"
        hub.touch()
        self.assertTrue(hub.wait(0, 5))
        hub.stop()
        self.assertEqual(hub.current()["rows"]["a"]["stage"], "t")

    def test_meter_names(self) -> None:
        hub = self.f.hub()
        self.f.rows[0]["stage"] = "x"
        self.settle(hub)
        names = {row.get("name") for row in meter.snapshot().get("rows", [])}
        for name in ("hub.build", "hub.touch", "hub.diff", "hub.events"):
            self.assertIn(name, names)


class MarkTests(unittest.TestCase):
    """1.9.x: the hub remembers which task changed (`mark`, the pending names of the next build), from touches, watched files and `marks`."""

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

    def later(self, hub: Hub, seconds: float) -> None:
        self.f.now += seconds
        hub.step()

    def test_a_touch_of_a_task_the_hub_holds_marks_that_task_only(self) -> None:
        hub = self.f.hub()
        a, b = hub.mark("a"), hub.mark("b")
        hub.touch("a")
        self.assertEqual((hub.mark("a"), hub.mark("b")), (a + 1, b))
        hub.touch("a")
        self.assertEqual(hub.mark("a"), a + 2)
        self.assertEqual((self.count("hub.touch"), self.count("hub.touch.named"), self.count("hub.touch.all")), (2, 2, 0))

    def test_a_touch_with_no_name_or_an_unknown_one_marks_every_task(self) -> None:
        hub = self.f.hub()
        a, b = hub.mark("a"), hub.mark("b")
        hub.touch()
        self.assertEqual((hub.mark("a"), hub.mark("b")), (a + 1, b + 1))
        hub.touch("made-just-now")
        self.assertEqual((hub.mark("a"), hub.mark("b")), (a + 2, b + 2))
        hub.touch("")
        self.assertEqual(hub.mark("a"), a + 3)
        self.assertEqual((self.count("hub.touch.named"), self.count("hub.touch.all")), (0, 3))
        self.assertEqual(hub.mark("made-just-now"), hub.mark("never-heard-of"))  # a name the hub does not hold: only what nobody could name

    def test_a_named_touch_still_marks_dirty_wakes_and_tells(self) -> None:
        hub = self.f.hub()
        told: List[str] = []
        hub.on_touch = told.append
        self.f.rows[0]["stage"] = "x"
        hub.touch("a")
        self.assertEqual(told, ["a"])
        self.f.now += statehub.COALESCE + 0.01
        hub.step()
        self.assertEqual(hub.current()["rows"]["a"]["stage"], "x")

    def test_the_first_build_is_all_and_a_named_touch_builds_for_its_name(self) -> None:
        hub = self.f.hub()
        self.assertEqual(hub._building, (True, frozenset()))  # noqa: SLF001
        hub.touch("a")
        self.later(hub, statehub.COALESCE + 0.01)
        self.assertEqual(hub._building, (False, frozenset({"a"})))  # noqa: SLF001
        hub.touch()
        self.later(hub, 1.0)
        self.assertEqual(hub._building, (True, frozenset()))  # noqa: SLF001

    def test_a_build_with_no_touch_behind_it_is_all(self) -> None:
        hub = self.f.hub()
        self.later(hub, statehub.IDLE_EVERY + 1)
        self.assertEqual(hub._building, (True, frozenset()))  # noqa: SLF001

    def test_pending_names_are_taken_by_the_build_and_put_back_when_it_raises(self) -> None:
        hub = self.f.hub()
        hub.touch("b")
        self.f.fail = True
        self.later(hub, statehub.COALESCE + 0.01)
        self.assertEqual(hub._building, (False, frozenset({"b"})))  # noqa: SLF001
        self.assertEqual(hub._pend_names, {"b"})  # noqa: SLF001 - the build failed: still to do
        hub.touch("a")  # arrives while the retry waits
        self.f.fail = False
        self.later(hub, statehub.RETRY_EVERY + 1)
        self.assertEqual(hub._building, (False, frozenset({"a", "b"})))  # noqa: SLF001
        self.assertEqual(hub._pend_names, set())  # noqa: SLF001

    def test_an_all_that_a_failed_build_took_is_put_back_too(self) -> None:
        hub = self.f.hub()
        hub.touch()
        self.f.fail = True
        self.later(hub, statehub.COALESCE + 0.01)
        self.f.fail = False
        self.later(hub, statehub.RETRY_EVERY + 1)
        self.assertEqual(hub._building, (True, frozenset()))  # noqa: SLF001

    def test_names_of_tasks_that_left_the_rows_are_dropped(self) -> None:
        hub = self.f.hub()
        hub.touch("b")
        self.f.rows = [row for row in self.f.rows if row["name"] != "b"]
        hub.touch("a")
        self.later(hub, statehub.COALESCE + 0.01)
        self.assertNotIn("b", hub._named)  # noqa: SLF001
        self.assertNotIn("b", hub._pend_names)  # noqa: SLF001
        self.assertEqual(hub.mark("b"), hub._all)  # noqa: SLF001
        hub.touch("b")  # not held any more: counts for every task
        self.assertEqual(hub.mark("a"), hub._all + hub._named["a"])  # noqa: SLF001

    def test_a_mark_never_goes_down_when_a_task_leaves_and_comes_back(self) -> None:
        hub = self.f.hub()
        hub.touch("a")
        hub.touch("a")
        read = [hub.mark("a")]
        gone = list(self.f.rows)
        self.f.rows = [row for row in self.f.rows if row["name"] != "a"]
        hub.touch("b")
        self.later(hub, statehub.COALESCE + 0.01)
        read.append(hub.mark("a"))  # a task the hub does not hold
        self.f.rows = gone
        hub.touch("b")
        self.later(hub, statehub.COALESCE + 0.01)
        read.append(hub.mark("a"))  # back
        self.assertEqual(read, sorted(read))
        self.assertGreaterEqual(read[-1], read[0])
        hub.touch("a")  # a change after the return is a number that no earlier read had
        self.assertNotIn(hub.mark("a"), read)

    def test_the_other_tasks_marks_move_up_once_when_a_count_is_dropped(self) -> None:
        hub = self.f.hub()
        hub.touch("a")
        hub.touch("a")
        before = hub.mark("b")
        self.f.rows = [row for row in self.f.rows if row["name"] != "a"]
        hub.touch("b")
        self.later(hub, statehub.COALESCE + 0.01)
        self.assertGreaterEqual(hub.mark("b"), before + 1)  # its own touch; and the dropped count, once

    def test_the_named_and_all_meters_count_every_look_even_when_the_hub_is_already_dirty(self) -> None:
        hub, paths = self.watch_case(lambda p: {p["a.json"]: "a"})
        hub.touch("b")  # dirty already: the old counters stay, the new ones count
        self.write(paths["a.json"])
        self.f.now += statehub.WATCH_EVERY + 0.1
        self.f.now -= statehub.COALESCE  # the touch's build is not due yet at the look
        hub._dirty_at = self.f.now  # noqa: SLF001
        hub._last_watch = 0.0  # noqa: SLF001
        hub.step()
        self.assertEqual((self.count("hub.missed"), self.count("hub.missed.named")), (0, 1))

    def watch_case(self, owners: Any) -> Any:
        folder = tempfile.mkdtemp()
        paths = {name: os.path.join(folder, name) for name in ("a.json", "b.json", "shared.json")}
        for path in paths.values():
            with open(path, "w") as handle:
                handle.write("1")
        hub = self.f.hub(watch=lambda: owners(paths))
        return hub, paths

    def write(self, path: str, text: str = "22") -> None:
        with open(path, "w") as handle:
            handle.write(text)

    def test_a_watched_file_of_one_task_marks_that_task_only(self) -> None:
        hub, paths = self.watch_case(lambda p: {p["a.json"]: "a", p["b.json"]: "b", p["shared.json"]: ""})
        a, b, calls = hub.mark("a"), hub.mark("b"), self.f.calls
        self.later(hub, statehub.WATCH_EVERY + 0.1)
        self.assertEqual((hub.mark("a"), hub.mark("b"), self.f.calls), (a, b, calls))
        self.write(paths["a.json"])
        self.later(hub, statehub.WATCH_EVERY + 0.1)
        self.assertEqual((hub.mark("a"), hub.mark("b")), (a + 1, b))
        self.assertEqual(self.f.calls, calls + 1)
        self.assertEqual(hub._building, (False, frozenset({"a"})))  # noqa: SLF001
        self.assertEqual((self.count("hub.missed"), self.count("hub.missed.named"), self.count("hub.missed.all")), (1, 1, 0))

    def test_a_watched_file_that_belongs_to_no_task_marks_all(self) -> None:
        hub, paths = self.watch_case(lambda p: {p["a.json"]: "a", p["shared.json"]: ""})
        a, b = hub.mark("a"), hub.mark("b")
        told: List[str] = []
        hub.on_touch = told.append
        self.write(paths["shared.json"])
        self.later(hub, statehub.WATCH_EVERY + 0.1)
        self.assertEqual((hub.mark("a"), hub.mark("b")), (a + 1, b + 1))
        self.assertEqual(hub._building, (True, frozenset()))  # noqa: SLF001
        self.assertEqual(told, [""])
        self.assertEqual((self.count("hub.missed.named"), self.count("hub.missed.all")), (0, 1))

    def test_two_tasks_and_the_shared_file_in_one_look(self) -> None:
        hub, paths = self.watch_case(lambda p: {p["a.json"]: "a", p["b.json"]: "b"})
        told: List[str] = []
        hub.on_touch = told.append
        self.write(paths["a.json"])
        self.write(paths["b.json"])
        self.later(hub, statehub.WATCH_EVERY + 0.1)
        self.assertEqual(sorted(told), ["a", "b"])
        self.assertEqual(hub._building, (False, frozenset({"a", "b"})))  # noqa: SLF001

    def test_a_list_of_paths_still_works_and_any_move_is_all(self) -> None:
        hub, paths = self.watch_case(lambda p: [p["a.json"], p["b.json"]])
        a, b = hub.mark("a"), hub.mark("b")
        self.write(paths["a.json"])
        self.later(hub, statehub.WATCH_EVERY + 0.1)
        self.assertEqual((hub.mark("a"), hub.mark("b")), (a + 1, b + 1))
        self.assertEqual((self.count("hub.missed.all"), self.count("hub.missed.named")), (1, 0))

    def test_a_watched_path_that_appears_or_goes_is_a_move_of_its_task(self) -> None:
        folder = tempfile.mkdtemp()
        there = os.path.join(folder, "t.json")
        listed = [True]
        hub = self.f.hub(watch=lambda: {there: "a"} if listed[0] else {})
        self.write(there, "1")
        a, b = hub.mark("a"), hub.mark("b")
        self.later(hub, statehub.WATCH_EVERY + 0.1)  # file made: its size changed from "missing"
        self.assertEqual((hub.mark("a"), hub.mark("b")), (a + 1, b))
        listed[0] = False  # the task is not open any more: its path leaves the list
        self.later(hub, statehub.WATCH_EVERY + 0.1)
        self.assertEqual((hub.mark("a"), hub.mark("b")), (a + 2, b))

    # ---- 1.9.x: two speeds, and the approvals file naming its tasks
    def speed_case(self) -> Any:
        folder = tempfile.mkdtemp()
        paths = {name: os.path.join(folder, name) for name in ("a.json", "a.log", "a.md", "b.json")}
        for path in paths.values():
            self.write(path, "1")
        owners = lambda p: {p["a.json"]: "a", p["a.log"]: "a", p["a.md"]: ("a", "slow"), p["b.json"]: "b"}  # noqa: E731
        return self.f.hub(watch=lambda: owners(paths)), paths

    def test_a_task_value_may_be_a_name_or_a_name_with_slow(self) -> None:
        hub, paths = self.speed_case()
        a, b = hub.mark("a"), hub.mark("b")
        self.write(paths["a.log"])  # a fast path of task a (a hook log)
        self.later(hub, statehub.WATCH_EVERY + 0.1)
        self.assertEqual((hub.mark("a"), hub.mark("b")), (a + 1, b))

    def test_fast_paths_are_looked_at_every_time_and_slow_ones_every_fifteen_seconds(self) -> None:
        hub, paths = self.speed_case()
        stats: List[str] = []
        real = os.stat

        def counted(path: Any, *args: Any, **kw: Any) -> Any:
            stats.append(str(path))
            return real(path, *args, **kw)

        with mock.patch.object(statehub.os, "stat", counted):
            for _ in range(5):  # 5 looks of 3.1 s: 15.5 s
                self.later(hub, statehub.WATCH_EVERY + 0.1)
        stats = [path for path in stats if path in paths.values()]
        slow = [path for path in stats if path == paths["a.md"]]
        fast = [path for path in stats if path == paths["a.json"]]
        self.assertEqual(len(fast), 5)
        self.assertEqual(len(slow), 1)  # its turn came once in 15.5 s

    def test_a_slow_path_changed_is_seen_at_its_turn_not_before(self) -> None:
        hub, paths = self.speed_case()
        a = hub.mark("a")
        self.write(paths["a.md"])
        self.later(hub, statehub.WATCH_EVERY + 0.1)
        self.assertEqual(hub.mark("a"), a)  # not its turn yet
        for _ in range(4):
            self.later(hub, statehub.WATCH_EVERY + 0.1)
        self.assertEqual(hub.mark("a"), a + 1)  # seen once, at the turn (about 15 s on)

    def test_the_first_slow_look_is_no_move(self) -> None:
        hub, paths = self.speed_case()
        a, calls = hub.mark("a"), self.f.calls
        for _ in range(6):  # past the first turn of the slow paths
            self.later(hub, statehub.WATCH_EVERY + 0.1)
        self.assertEqual((hub.mark("a"), self.f.calls), (a, calls))

    def test_a_slow_path_new_to_the_list_is_a_baseline_but_one_that_appears_later_is_a_move(self) -> None:
        folder = tempfile.mkdtemp()
        there, late = os.path.join(folder, "t.json"), os.path.join(folder, "late.md")
        listed = {there: "a"}
        hub = self.f.hub(watch=lambda: dict(listed))
        self.write(there, "1")
        self.later(hub, statehub.WATCH_EVERY + 0.1)
        a = hub.mark("a")
        listed[late] = ("a", "slow")  # the task opened: its slow path is new to the list
        for _ in range(6):
            self.later(hub, statehub.WATCH_EVERY + 0.1)
        self.assertEqual(hub.mark("a"), a)
        self.write(late, "x")  # the file is made after it was watched as missing
        for _ in range(6):
            self.later(hub, statehub.WATCH_EVERY + 0.1)
        self.assertEqual(hub.mark("a"), a + 1)

    def test_a_change_during_a_build_is_still_seen_at_the_next_look(self) -> None:
        hub, paths = self.speed_case()
        for _ in range(6):
            self.later(hub, statehub.WATCH_EVERY + 0.1)
        original = self.f.build

        def build_and_write() -> Dict[str, Any]:
            data = original()
            self.write(paths["a.json"], "during")  # fast path changes while the build runs
            self.write(paths["a.md"], "during")  # slow one too
            return data

        hub._build = build_and_write  # noqa: SLF001
        hub.touch("b")
        self.later(hub, statehub.COALESCE + 0.1)  # the build that writes
        hub._build = original  # noqa: SLF001
        a = hub.mark("a")
        self.later(hub, statehub.WATCH_EVERY + 0.1)
        self.assertEqual(hub.mark("a"), a + 1)  # the fast one, at the next look
        for _ in range(6):
            self.later(hub, statehub.WATCH_EVERY + 0.1)
        self.assertGreaterEqual(hub.mark("a"), a + 2)  # the slow one, at its turn

    def test_the_meter_counts_the_paths_looked_at(self) -> None:
        hub, _paths = self.speed_case()
        base = self.count("hub.watch.paths")
        self.later(hub, statehub.WATCH_EVERY + 0.1)
        self.assertEqual(self.count("hub.watch.paths") - base, 3)  # a.json, a.log, b.json: the slow one is not due

    def test_explain_names_the_tasks_of_a_moved_shared_path_and_is_asked_only_when_it_moved(self) -> None:
        hub, paths = self.watch_case(lambda p: {p["a.json"]: "a", p["shared.json"]: ""})
        asked: List[str] = []
        hub.explain = lambda path: asked.append(path) or ["b"]
        a, b = hub.mark("a"), hub.mark("b")
        self.later(hub, statehub.WATCH_EVERY + 0.1)
        self.assertEqual(asked, [])
        self.write(paths["shared.json"])
        self.later(hub, statehub.WATCH_EVERY + 0.1)
        self.assertEqual(asked, [paths["shared.json"]])
        self.assertEqual((hub.mark("a"), hub.mark("b")), (a, b + 1))
        self.assertEqual((self.count("hub.missed.named"), self.count("hub.missed.all")), (1, 0))

    def test_explain_that_says_none_or_raises_marks_all(self) -> None:
        for answer in (lambda path: None, lambda path: 1 / 0):
            hub, paths = self.watch_case(lambda p: {p["shared.json"]: ""})
            hub.explain = answer
            a, b = hub.mark("a"), hub.mark("b")
            self.write(paths["shared.json"])
            self.later(hub, statehub.WATCH_EVERY + 0.1)
            self.assertEqual((hub.mark("a"), hub.mark("b")), (a + 1, b + 1))

    def test_a_file_that_moved_before_a_build_still_moves_its_mark_and_is_in_the_build(self) -> None:
        hub, paths = self.watch_case(lambda p: {p["a.json"]: "a", p["b.json"]: "b"})
        a, b = hub.mark("a"), hub.mark("b")
        self.write(paths["a.json"])
        hub.touch("b")  # a build is due, and no look of the watch came first
        self.f.now += statehub.COALESCE + 0.1
        hub.step()
        self.assertEqual((hub.mark("a"), hub.mark("b")), (a + 1, b + 1))
        self.assertEqual(self.count("hub.missed"), 0)  # no look started this build
        self.assertEqual(self.count("hub.missed.named"), 1)

    def test_the_names_of_a_file_that_moved_before_a_build_are_in_what_the_build_is_for(self) -> None:
        hub, paths = self.watch_case(lambda p: {p["a.json"]: "a", p["b.json"]: "b"})
        told: List[str] = []
        hub.on_touch = told.append
        self.write(paths["a.json"])
        hub._dirty = True  # noqa: SLF001
        hub._refresh(self.f.now)  # noqa: SLF001
        self.assertEqual(hub._building, (False, frozenset({"a"})))  # noqa: SLF001
        self.assertEqual(told, ["a"])

    def test_a_marks_key_that_moved_before_a_build_still_moves_its_mark(self) -> None:
        box: Dict[str, Any] = {"": 0, "a": 1}
        hub = Hub(self.f.build, marks=lambda: dict(box), clock=self.f.clock)
        hub.step()
        a, b = hub.mark("a"), hub.mark("b")
        box["a"] = 2
        hub._dirty = True  # noqa: SLF001
        hub._refresh(self.f.now)  # noqa: SLF001
        self.assertEqual((hub.mark("a"), hub.mark("b")), (a + 1, b))
        self.assertEqual(hub._building, (False, frozenset({"a"})))  # noqa: SLF001
        self.assertEqual(self.count("hub.marks"), 0)

    def test_the_first_build_counts_no_move(self) -> None:
        hub, _paths = self.watch_case(lambda p: {p["a.json"]: "a"})
        self.assertEqual((self.count("hub.missed.named"), self.count("hub.missed.all")), (0, 0))
        self.assertEqual(hub.mark("a"), 0)

    def test_peek_gives_the_snapshot_and_never_builds(self) -> None:
        hub = Hub(self.f.build, clock=self.f.clock)
        self.assertIsNone(hub.peek())
        self.assertEqual(self.f.calls, 0)
        hub.step()
        self.assertEqual(sorted(hub.peek()["rows"]), ["a", "b"])  # type: ignore[index]

    def marked(self, value: Any) -> Any:
        box = [value]
        hub = Hub(self.f.build, marks=lambda: box[0], clock=self.f.clock)
        hub.step()
        return hub, box

    def move_marks(self, hub: Hub) -> None:
        self.later(hub, statehub.MARKS_EVERY + 0.01)
        self.later(hub, statehub.COALESCE + 0.01)

    def test_a_changed_task_key_of_dict_marks_marks_that_task(self) -> None:
        hub, box = self.marked({"": 1, "a": "x", "b": "y"})
        a, b = hub.mark("a"), hub.mark("b")
        box[0] = {"": 1, "a": "z", "b": "y"}
        self.move_marks(hub)
        self.assertEqual((hub.mark("a"), hub.mark("b")), (a + 1, b))
        self.assertEqual(hub._building, (False, frozenset({"a"})))  # noqa: SLF001
        self.assertEqual((self.count("hub.marks"), self.count("hub.marks.named"), self.count("hub.marks.all")), (1, 1, 0))

    def test_a_new_or_gone_task_key_marks_that_task(self) -> None:
        hub, box = self.marked({"": 1, "a": "x"})
        a, b = hub.mark("a"), hub.mark("b")
        box[0] = {"": 1, "a": "x", "b": "new"}
        self.move_marks(hub)
        self.assertEqual((hub.mark("a"), hub.mark("b")), (a, b + 1))
        box[0] = {"": 1, "b": "new"}
        self.move_marks(hub)
        self.assertEqual((hub.mark("a"), hub.mark("b")), (a + 1, b + 1))

    def test_a_changed_general_key_marks_all(self) -> None:
        hub, box = self.marked({"": 1, "a": "x"})
        a, b = hub.mark("a"), hub.mark("b")
        box[0] = {"": 2, "a": "x"}
        self.move_marks(hub)
        self.assertEqual((hub.mark("a"), hub.mark("b")), (a + 1, b + 1))
        self.assertEqual((self.count("hub.marks.all"), self.count("hub.marks.named")), (1, 0))
        self.assertEqual(hub._building, (True, frozenset()))  # noqa: SLF001

    def test_marks_that_are_not_a_dict_still_work_as_all(self) -> None:
        hub, box = self.marked("one")
        a, b = hub.mark("a"), hub.mark("b")
        box[0] = "two"
        self.move_marks(hub)
        self.assertEqual((hub.mark("a"), hub.mark("b")), (a + 1, b + 1))
        self.assertEqual(self.count("hub.marks.all"), 1)

    def test_marks_moved_compares_key_by_key(self) -> None:
        self.assertEqual(Hub._marks_moved({"": 1, "a": 1}, {"": 1, "a": 1}), (False, set()))  # noqa: SLF001
        self.assertEqual(Hub._marks_moved({"": 1}, {"": 1, "a": 1}), (False, {"a"}))  # noqa: SLF001
        self.assertEqual(Hub._marks_moved({"": 1, "a": 1}, {"": 2}), (True, {"a"}))  # noqa: SLF001
        self.assertEqual(Hub._marks_moved(None, {"": 1}), (True, set()))  # noqa: SLF001
        self.assertEqual(Hub._marks_moved((1, 2), (1, 2)), (False, set()))  # noqa: SLF001


class Scripted:
    """A stand-in hub for the two looks: `compare` gives the next answer in the list; the clock moves with every sleep."""

    def __init__(self, looks: List[List[Dict[str, str]]], rebuild_at: float = 0.0) -> None:
        self.looks, self.now, self.rebuild_at, self.compares = list(looks), 0.0, rebuild_at, 0

    def builds(self) -> int:
        return 1 if self.now >= self.rebuild_at and self.compares else 0

    def compare(self) -> List[Dict[str, str]]:
        self.compares += 1
        return self.looks.pop(0) if self.looks else []

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def clock(self) -> float:
        return self.now


class PartTests(unittest.TestCase):
    """1.9.x step 33: a build for named tasks only goes through `part`; anything doubtful, and the safety net, build everything."""

    def setUp(self) -> None:
        self.f = Fake()
        self.addCleanup(meter.enable, False)
        quiet = mock.patch.object(statehub, "trouble", lambda what: None)
        quiet.start()
        self.addCleanup(quiet.stop)
        meter.enable(True)
        self.parts: List[Any] = []
        self.answer: Any = "rows"  # what `part` gives: "rows" (the rows of the Fake with the named ones changed), None, or an exception to raise

    def part(self, names: Any, tick: bool, snap: Dict[str, Any], aux: Any) -> Any:
        self.parts.append((set(names), tick, aux))
        if isinstance(self.answer, Exception):
            raise self.answer
        if self.answer is None:
            return None
        rows = [dict(row, **({"stage": self.f.rows[0]["stage"]} if row["name"] in names else {})) for row in snap["rows"].values()]
        return dict(self.f.extra, rows=rows, _aux={"computed": len(names)})

    def make(self) -> Hub:
        hub = Hub(lambda: dict(self.f.build(), _aux={"full": True}), clock=self.f.clock)  # a build of everything leaves its own `_aux`, as the board's does
        hub.part = self.part
        hub.step()
        return hub

    def count(self, name: str) -> int:
        for row in meter.snapshot().get("rows", []):
            if row.get("name") == name:
                return int(row.get("n", 0))
        return 0

    def later(self, hub: Hub, seconds: float) -> None:
        self.f.now += seconds
        hub.step()

    def test_a_build_for_a_named_task_goes_through_part_and_is_counted(self) -> None:
        hub = self.make()
        calls = self.f.calls
        self.f.rows[0]["stage"] = "moved"
        hub.touch("a")
        self.later(hub, statehub.COALESCE + 0.01)
        self.assertEqual((self.f.calls, [(item[0], item[1]) for item in self.parts]), (calls, [({"a"}, False)]))
        self.assertEqual(hub.current()["rows"]["a"]["stage"], "moved")
        self.assertEqual(hub.current()["rows"]["a"]["v"], 2)
        self.assertEqual((self.count("hub.build.part"), self.count("hub.build.part.rows"), self.count("hub.build.full"), self.count("hub.build.full.rows")), (1, 1, 1, 2))
        self.assertEqual(hub._building, (False, frozenset({"a"})))  # noqa: SLF001

    def test_what_part_leaves_under_aux_is_kept_for_the_next_part_and_is_in_no_row_or_extra(self) -> None:
        hub = self.make()
        hub.touch("a")
        self.later(hub, statehub.COALESCE + 0.01)
        hub.touch("b")
        self.later(hub, statehub.COALESCE + 0.01 + statehub.BUILD_GAP_MAX)
        self.assertEqual([item[2] for item in self.parts], [{"full": True}, {"computed": 1}])  # what the first build of everything left, then what the first part left
        self.assertNotIn("_aux", hub.current()["extra"])
        self.assertTrue(all("_aux" not in row for row in hub.current()["rows"].values()))
        self.assertNotIn("_aux", [item["field"] for item in hub.compare()])  # a build from the start does not report what the hub keeps for itself

    def test_a_touch_that_names_nobody_builds_everything(self) -> None:
        hub = self.make()
        hub.touch()
        self.later(hub, statehub.COALESCE + 0.01)
        self.assertEqual((self.parts, self.count("hub.build.full")), ([], 2))

    def test_a_part_that_gives_nothing_or_raises_is_a_build_of_everything(self) -> None:
        hub = self.make()
        for answer in (None, RuntimeError("boom")):
            self.answer = answer
            calls, full = self.f.calls, self.count("hub.build.full")
            hub.touch("a")
            self.later(hub, statehub.COALESCE + 0.01 + statehub.BUILD_GAP_MAX)
            self.later(hub, statehub.COALESCE + 0.01)  # the urgent try gave nothing: everything is built as a change nobody could name, after the pause
            self.assertEqual((self.f.calls, self.count("hub.build.full")), (calls + 1, full + 1))
        self.assertEqual(self.count("hub.build.fallback"), 2)
        self.assertEqual(self.count("hub.build.part"), 0)

    def test_a_build_with_no_name_and_no_clock_to_look_at_is_a_build_of_everything(self) -> None:
        hub = self.make()
        hub._dirty, hub._dirty_at = True, self.f.now  # noqa: SLF001 - dirty with nothing named: doubtful
        self.later(hub, statehub.COALESCE + 0.01)
        self.assertEqual((self.parts, self.count("hub.build.full")), ([], 2))

    def test_with_no_touch_part_looks_at_the_clock_every_light_every_and_everything_every_idle_every(self) -> None:
        hub = self.make()
        self.later(hub, statehub.LIGHT_EVERY + 0.5)
        self.assertEqual([(item[0], item[1]) for item in self.parts], [(set(), True)])
        self.assertEqual((self.count("hub.build.part"), self.count("hub.build.part.rows")), (1, 0))
        self.later(hub, statehub.LIGHT_EVERY - 1)
        self.assertEqual(len(self.parts), 1)  # not yet
        for _ in range(int(statehub.IDLE_EVERY / statehub.LIGHT_EVERY)):
            self.later(hub, statehub.LIGHT_EVERY + 0.5)
        self.assertEqual(self.count("hub.build.full"), 2)  # the safety net: one build of everything inside IDLE_EVERY plus a light one
        self.assertEqual(IDLE_SHOULD_BE, statehub.IDLE_EVERY)

    def test_named_touches_that_never_stop_do_not_hold_the_build_of_everything_back(self) -> None:
        hub = self.make()
        full = self.count("hub.build.full")
        waited = 0.0
        while waited <= statehub.IDLE_EVERY + 10:
            hub.touch("a")
            self.later(hub, statehub.COALESCE + 0.01 + statehub.BUILD_GAP_MAX)
            waited += statehub.COALESCE + 0.01 + statehub.BUILD_GAP_MAX
        self.assertEqual(self.count("hub.build.full"), full + 1)
        self.assertGreater(self.count("hub.build.part"), 5)

    def test_a_failed_part_build_gives_back_the_names(self) -> None:
        hub = self.make()
        hub.touch("a")
        self.f.fail = True
        self.later(hub, statehub.COALESCE + 0.01)
        self.assertIn("a", hub._pend_names | set(hub._building[1]))  # noqa: SLF001
        self.f.fail = False
        self.later(hub, statehub.RETRY_EVERY + 0.1)
        self.assertEqual(hub.current()["order"], ["a", "b"])

    def test_without_part_the_idle_build_is_idle_every_and_a_build_for_a_name_is_a_whole_build(self) -> None:
        hub = self.f.hub()
        calls = self.f.calls
        self.f.now += statehub.LIGHT_EVERY + 1
        hub.step()
        self.assertEqual(self.f.calls, calls)
        hub.touch("a")
        self.f.now += statehub.COALESCE + 0.01
        hub.step()
        self.assertEqual((self.f.calls, hub._building), (calls + 1, (False, frozenset({"a"}))))  # noqa: SLF001


IDLE_SHOULD_BE = 900.0  # the first step of the scan ladder (it was 120 s until 2026-11-28, then a decision of the person: the scan is insurance for what nobody tells the board of); a change of it is a decision


class TierTests(unittest.TestCase):
    """1.9.x step 52: an urgent touch of a named task is built at once, that row alone, and is not held back by the pause after the last build; a routine one is gathered and built at most every ROUTINE_EVERY seconds."""

    setUp, part, make, count, later = PartTests.setUp, PartTests.part, PartTests.make, PartTests.count, PartTests.later

    def quiet_hub(self) -> Hub:
        hub = self.make()
        self.later(hub, statehub.ROUTINE_EVERY + statehub.BUILD_GAP_MAX + 1)  # the pause after the first build is over, so is the routine wait
        self.parts.clear()
        return hub

    def test_an_urgent_touch_inside_the_pause_is_built_at_once_and_alone(self) -> None:
        hub = self.quiet_hub()
        self.f.rows[0]["stage"] = "x"
        hub.touch("a")
        self.later(hub, statehub.COALESCE + 0.01)
        self.f.rows[0]["stage"] = "y"
        hub._gap_until = self.f.now + 4.0  # noqa: SLF001 - the last build was long: a change of the old kind would wait for this
        hub.touch("a")
        self.later(hub, statehub.COALESCE + 0.01)
        self.assertEqual([item[0] for item in self.parts], [{"a"}, {"a"}])
        self.assertEqual(hub.current()["rows"]["a"]["stage"], "y")
        self.assertEqual(self.count("hub.build.urgent"), 2)

    def test_routine_touches_are_gathered_and_built_once_per_routine_wait(self) -> None:
        hub = self.quiet_hub()
        self.f.rows[0]["stage"] = "r1"
        hub.touch("a", walk=False, urgent=False)
        self.later(hub, statehub.COALESCE + 0.01)
        self.assertEqual([item[0] for item in self.parts], [{"a"}])  # the first one after a quiet time is built at once
        self.f.rows[0]["stage"] = "r2"
        hub.touch("a", walk=False, urgent=False)
        hub.touch("b", walk=False, urgent=False)
        self.later(hub, statehub.COALESCE + 0.01)
        self.later(hub, 2.0)
        self.assertEqual(len(self.parts), 1)  # inside the routine wait: gathered
        self.later(hub, statehub.ROUTINE_EVERY)
        self.assertEqual([item[0] for item in self.parts], [{"a"}, {"a", "b"}])  # one build for both
        self.assertEqual(hub.current()["rows"]["a"]["stage"], "r2")

    def test_an_urgent_touch_goes_first_and_leaves_the_routine_ones_pending(self) -> None:
        hub = self.quiet_hub()
        self.f.rows[0]["stage"] = "r1"
        hub.touch("a", walk=False, urgent=False)
        self.later(hub, statehub.COALESCE + 0.01)
        self.parts.clear()
        hub.touch("a", walk=False, urgent=False)  # routine, inside the wait
        hub.touch("b")  # urgent
        self.later(hub, statehub.COALESCE + 0.01)
        self.assertEqual([item[0] for item in self.parts], [{"b"}])  # only the urgent row
        self.later(hub, statehub.ROUTINE_EVERY)
        self.assertEqual([item[0] for item in self.parts], [{"b"}, {"a"}])  # the routine one later

    def test_a_touch_that_says_nothing_is_urgent(self) -> None:
        hub = self.quiet_hub()
        hub.touch("a")
        self.assertEqual(self.count("hub.touch.urgent"), 1)
        hub.touch("a", walk=False, urgent=False)
        self.assertEqual(self.count("hub.touch.routine"), 1)

    def test_a_change_nobody_can_name_still_waits_for_the_pause(self) -> None:
        hub = self.quiet_hub()
        hub._gap_until = self.f.now + 4.0  # noqa: SLF001
        hub.touch()
        self.later(hub, statehub.COALESCE + 0.01)
        self.assertEqual(self.parts, [])
        self.later(hub, 4.0)
        self.assertEqual(self.count("hub.build.full"), 2)

    def test_a_name_the_hub_does_not_hold_is_built_alone_when_part_can(self) -> None:
        hub = self.quiet_hub()
        full = self.count("hub.build.full")
        mark = hub.mark("a")
        hub.touch("made")
        self.assertEqual(hub.mark("a"), mark + 1)  # every task's mark moves, as for any change nobody could place
        self.later(hub, statehub.COALESCE + 0.01)
        self.assertEqual([item[0] for item in self.parts], [{"made"}])
        self.assertEqual(self.count("hub.build.full"), full)

    def test_a_name_the_hub_does_not_hold_builds_everything_when_part_cannot(self) -> None:
        hub = self.quiet_hub()
        self.answer = None
        full = self.count("hub.build.full")
        hub.touch("made")
        self.later(hub, statehub.COALESCE + 0.01)
        self.later(hub, statehub.COALESCE + 0.01)
        self.assertEqual(self.count("hub.build.full"), full + 1)


class SliceTests(unittest.TestCase):
    """1.9.x step 52: a scan builds its rows a few at a time and lets urgent work in between; its difference is counted when the round has ended."""

    def setUp(self) -> None:
        self.f = Fake()
        self.addCleanup(meter.enable, False)
        quiet = mock.patch.object(statehub, "trouble", lambda what: None)
        quiet.start()
        self.addCleanup(quiet.stop)
        meter.enable(True)
        self.f.rows = [{"name": "t%02d" % at, "stage": "plan"} for at in range(10)]
        self.parts: List[Any] = []
        self.urgent_at: Dict[int, str] = {}  # piece number -> a name to touch (urgent) just before that piece is built
        self.hub: Any = None

    def part(self, names: Any, tick: bool, snap: Dict[str, Any], aux: Any) -> Any:
        if len(self.parts) in self.urgent_at and self.hub is not None:
            self.hub.touch(self.urgent_at.pop(len(self.parts)))
        self.parts.append(set(names))
        rows = [dict(row, **({"stage": self.f.rows[int(row["name"][1:])]["stage"]} if row["name"] in names else {})) for row in snap["rows"].values()]
        return dict(self.f.extra, rows=rows, _aux={"computed": len(names)})

    def make(self) -> Hub:
        hub = Hub(lambda: dict(self.f.build(), _aux={"full": True}), clock=self.f.clock)
        hub.part = self.part
        hub.scan_set = lambda snap: set(snap["rows"])
        hub.step()
        self.hub = hub
        return hub

    def count(self, name: str) -> int:
        for row in meter.snapshot().get("rows", []):
            if row.get("name") == name:
                return int(row.get("n", 0))
        return 0

    def test_a_scan_builds_the_rows_in_pieces(self) -> None:
        hub = self.make()
        self.f.now += statehub.IDLE_EVERY + 1
        hub.step()
        scan_pieces = [piece for piece in self.parts if len(piece) <= statehub.SLICE and piece]
        built = set().union(*scan_pieces)
        self.assertEqual(built, {row["name"] for row in self.f.rows})
        self.assertGreaterEqual(len([piece for piece in scan_pieces if len(piece) == statehub.SLICE]), 2)
        self.assertEqual(hub.scan_info()["scans"], 1)  # one round, counted once
        self.assertGreaterEqual(self.count("hub.scan.slice"), 2)

    def test_an_urgent_touch_is_built_between_two_pieces(self) -> None:
        hub = self.make()
        self.urgent_at[2] = "t09"  # while the first piece is built (the calls before it: the light build of the step, the light build of the scan)
        self.f.now += statehub.IDLE_EVERY + 1
        self.f.rows[9]["stage"] = "urgent"
        hub.step()
        pieces = [piece for piece in self.parts if piece]
        first_scan_piece = next(at for at, piece in enumerate(pieces) if len(piece) == statehub.SLICE)
        self.assertIn({"t09"}, pieces[first_scan_piece + 1:first_scan_piece + 3])  # right after the first piece, before the last pieces
        self.assertEqual(hub.current()["rows"]["t09"]["stage"], "urgent")

    def test_a_difference_is_counted_when_the_whole_round_has_ended(self) -> None:
        hub = self.make()
        self.f.now += statehub.IDLE_EVERY + 1
        self.f.rows[9]["stage"] = "hand edit"  # nobody told: the last piece finds it
        hub.step()
        self.assertEqual(hub.scan_info()["diffs"], 1)
        self.assertEqual(hub.scan_info()["scans"], 1)
        self.assertEqual(hub.scan_info()["last_diff"], ["t09"])


class StreamTests(unittest.TestCase):
    """1.9.x step 52 (regression seen on a slow copy): under a steady stream of urgent and routine touches, urgent rows are built soon, routine rows within ROUTINE_EVERY, a row that changes with the clock within LIGHT_EVERY
    (during the stream and after it), and a name the board cannot place alone does not make full builds outside the pause."""

    BUILD = 0.7  # seconds a build takes, and more for each row it builds
    FULL = 20.0  # a build of everything

    def setUp(self) -> None:
        self.now = 1000.0
        self.addCleanup(meter.enable, False)
        quiet = mock.patch.object(statehub, "trouble", lambda what: None)
        quiet.start()
        self.addCleanup(quiet.stop)
        meter.enable(True)
        self.names = ["u1", "u2", "r1", "r2", "r3", "r4", "r5", "r6", "clk"]
        self.truth: Dict[str, Any] = {name: 0 for name in self.names}
        self.cutoff = 1040.0  # the clock row stops working at this time
        self.fulls = 0
        self.longest = 0.0

    def clock(self) -> float:
        return self.now

    def row(self, name: str) -> Dict[str, Any]:
        if name == "clk":
            return {"name": "clk", "state": "working" if self.now < self.cutoff else "quiet"}
        return {"name": name, "stage": self.truth[name]}

    def build(self) -> Dict[str, Any]:
        self.fulls += 1
        self.now += self.FULL
        self.longest = max(self.longest, self.FULL)
        return {"rows": [self.row(name) for name in self.names], "_aux": {}}

    def part(self, names: Any, tick: bool, snap: Dict[str, Any], aux: Any) -> Any:
        if any(name not in snap["rows"] for name in names):
            return None  # a name the board cannot place alone
        chosen = set(names) | ({"clk"} if tick else set())
        took = self.BUILD * (1 + len(chosen))
        self.now += took
        self.longest = max(self.longest, took)
        return {"rows": [self.row(name) if name in chosen else dict(snap["rows"][name]) for name in snap["order"]], "_aux": {"computed": len(chosen)}}

    def hub(self) -> Hub:
        hub = Hub(self.build, clock=self.clock)
        hub.part = self.part
        hub.step()
        self.fulls = 0
        return hub

    def run_stream(self, hub: Hub, until: float, stream_until: float, ghost: bool = False) -> Dict[str, float]:
        late: Dict[str, float] = {}
        told: Dict[str, Any] = {}
        beat = 0
        next_touch = self.now
        while self.now < until:
            self.now += 0.1
            while self.now >= next_touch and next_touch < stream_until:
                next_touch += 0.25
                beat += 1
                name = self.names[beat % 8]  # clk is never touched
                self.truth[name] = beat
                told[name] = (beat, self.now)
                hub.touch(name, walk=False, urgent=name.startswith("u"))
                if ghost and beat % 8 == 0:
                    hub.touch("nobody-" + str(beat))
            hub.step()
            snap = hub.current()["rows"]
            for name, (value, at) in list(told.items()):
                if snap[name]["stage"] == value:
                    del told[name]
                    late[name] = max(late.get(name, 0.0), self.now - at)
            late["clk_quiet_at"] = late.get("clk_quiet_at") or (self.now if snap["clk"]["state"] == "quiet" else 0.0)
        return late

    def test_every_kind_of_row_is_built_in_time_during_the_stream_and_after_it(self) -> None:
        hub = self.hub()
        late = self.run_stream(hub, 1300.0, 1150.0)
        self.assertLessEqual(max(late["u1"], late["u2"]), statehub.COALESCE + 2 * self.longest + 0.5)  # waits for the build that runs, then its own
        self.assertLessEqual(max(late[name] for name in ("r1", "r2", "r3", "r4", "r5", "r6")), statehub.ROUTINE_EVERY + 4 * self.longest)
        self.assertGreater(late["clk_quiet_at"], 0.0)
        self.assertLessEqual(late["clk_quiet_at"] - self.cutoff, statehub.LIGHT_EVERY + 2 * self.longest + 5)  # the clock row, while the stream still runs
        self.assertEqual(hub.current()["rows"]["clk"]["state"], "quiet")
        self.assertEqual(self.fulls, 0)

    def test_the_clock_row_is_built_after_the_stream_stops_too(self) -> None:
        hub = self.hub()
        self.cutoff = 1160.0
        self.run_stream(hub, 1150.0, 1150.0)
        self.assertEqual(hub.current()["rows"]["clk"]["state"], "working")
        self.run_stream(hub, 1160.0 + statehub.LIGHT_EVERY + 3 * self.longest, 0.0)
        self.assertEqual(hub.current()["rows"]["clk"]["state"], "quiet")

    def test_routine_builds_are_small_and_leave_room_for_an_urgent_one(self) -> None:
        hub = self.hub()
        self.run_stream(hub, 1060.0, 1050.0)
        for name in ("r1", "r2", "r3", "r4", "r5", "r6"):
            hub.touch(name, walk=False, urgent=False)
        hub._last_try = self.now  # noqa: SLF001 - not the time of the light build
        before = meter_count("hub.build.part.rows", "hub.build.part")
        self.now += statehub.ROUTINE_EVERY + 1
        hub.step()
        rows, builds = (meter_count("hub.build.part.rows", "hub.build.part")[i] - before[i] for i in (0, 1))
        self.assertEqual(builds, 1)
        self.assertLessEqual(rows, statehub.SLICE + 1)  # a few rows (and the clock row), not all six

    def test_names_nobody_can_place_do_not_make_full_builds_outside_the_pause(self) -> None:
        hub = self.hub()
        self.run_stream(hub, 1200.0, 1100.0, ghost=True)
        span = 200.0
        self.assertLessEqual(self.fulls, span / (self.FULL + statehub.BUILD_GAP_MAX) + 1)


def meter_count(*names: str) -> List[int]:
    found = {row.get("name"): int(row.get("n", 0)) for row in meter.snapshot().get("rows", [])}
    return [found.get(name, 0) for name in names]


class LightSliceTests(unittest.TestCase):
    """1.9.x step 52 (after the slow copy): the light build builds the clock rows a few at a time, with urgent work in between, and the meter says how long each kind of build took and how long an urgent touch waited."""

    def setUp(self) -> None:
        self.f = Fake()
        self.addCleanup(meter.enable, False)
        quiet = mock.patch.object(statehub, "trouble", lambda what: None)
        quiet.start()
        self.addCleanup(quiet.stop)
        meter.enable(True)
        self.f.rows = [{"name": "t%02d" % at, "stage": "plan"} for at in range(3)] + [{"name": "c%02d" % at, "state": "working"} for at in range(10)]
        self.pieces: List[Any] = []
        self.hub: Any = None
        self.touch_at: Dict[int, str] = {}
        self.spend = 0.5

    def part(self, names: Any, tick: bool, snap: Dict[str, Any], aux: Any) -> Any:
        if len(self.pieces) in self.touch_at:
            self.hub.touch(self.touch_at.pop(len(self.pieces)))
        self.pieces.append((set(names), tick))
        self.f.now += self.spend
        rows = [dict(row, stage="built") if row["name"] in names else dict(row) for row in snap["rows"].values()]
        return dict(self.f.extra, rows=rows, _aux={"computed": len(names)})

    def make(self) -> Hub:
        hub = Hub(lambda: dict(self.f.build(), _aux={}), clock=self.f.clock)
        hub.part = self.part
        hub.clock_set = lambda snap: [name for name in snap["rows"] if name.startswith("c")]
        hub.step()
        self.hub = hub
        return hub

    def stat(self, name: str) -> Any:
        for row in meter.snapshot().get("rows", []):
            if row.get("name") == name:
                return row
        return {}

    def test_the_clock_rows_are_built_a_few_at_a_time_and_an_urgent_touch_goes_between(self) -> None:
        hub = self.make()
        self.touch_at[0] = "t01"  # while the first light piece is built
        self.f.now += statehub.LIGHT_EVERY + 1
        hub.step()
        built = [names for names, tick in self.pieces if names]
        light = [names for names in built if names & {"c%02d" % at for at in range(10)}]
        self.assertTrue(all(len(names) <= statehub.SLICE for names in light))
        self.assertEqual(set().union(*light), {"c%02d" % at for at in range(10)})
        self.assertGreaterEqual(len(light), 3)
        self.assertTrue(all(tick is False for _names, tick in self.pieces))  # the pieces name their rows: no clock to look at in them
        order = [names for names in built]
        self.assertEqual(order.index({"t01"}), order.index(light[0]) + 1)  # right after the first piece, before the others
        self.assertGreaterEqual(self.stat("hub.light.slice").get("n", 0), 2)

    def test_the_meter_has_the_wall_time_of_each_kind_and_the_wait_and_lag_of_an_urgent_touch(self) -> None:
        hub = self.make()
        self.f.now += statehub.LIGHT_EVERY + 1
        hub.step()
        hub.touch("t00")
        self.f.now += statehub.COALESCE + 0.01
        hub.step()
        self.assertGreater(self.stat("hub.time.light").get("n", 0), 0)
        self.assertEqual(self.stat("hub.time.urgent").get("n"), 1)
        self.assertEqual(self.stat("hub.urgent.waited").get("n"), 1)
        lag = self.stat("hub.urgent.lag")
        self.assertEqual(lag.get("n"), 1)
        self.assertGreaterEqual(lag.get("max_ms", 0), (statehub.COALESCE + self.spend) * 1000 - 50)  # from the touch to the publish: the coalescing and the build
        hub.touch("t01", walk=False, urgent=False)
        self.f.now += statehub.ROUTINE_EVERY + 1
        hub.step()
        self.assertEqual(self.stat("hub.urgent.lag").get("n"), 1)  # a routine touch is not an urgent one
        self.assertGreater(self.stat("hub.time.routine").get("n", 0), 0)


class FullSliceTests(LightSliceTests):
    """1.9.x step 52: a change nobody could name is built as part builds over the rows held, a few at a time, with urgent work between them, while the folders are the ones the last build saw; the light build with `clock_set` is counted from the clock rows' own time."""

    def make(self) -> Hub:
        hub = super().make()
        hub.can_slice = lambda aux: self.same
        return hub

    same = True

    def test_a_build_of_everything_is_made_in_pieces_with_urgent_work_between(self) -> None:
        hub = self.make()
        full = self.stat("hub.build.full").get("n", 0)
        self.touch_at[0] = "t01"
        hub.touch()  # nobody named it
        self.f.now += statehub.COALESCE + statehub.BUILD_GAP_MAX + 0.1
        hub.step()
        built = [names for names, _tick in self.pieces if names]
        self.assertEqual(self.stat("hub.build.full").get("n", 0), full)  # no build of everything in one piece
        self.assertTrue(all(len(names) <= statehub.SLICE or names == {"t01"} for names in built))
        self.assertEqual(set().union(*built), {row["name"] for row in self.f.rows})
        self.assertEqual(built.index({"t01"}), 1)  # between the first piece and the second
        self.assertGreaterEqual(self.stat("hub.full.slice").get("n", 0), 2)
        self.assertFalse(hub._pend_all)  # noqa: SLF001

    def test_with_the_folders_changed_it_is_one_piece_as_before(self) -> None:
        hub = self.make()
        type(self).same = False
        self.addCleanup(setattr, type(self), "same", True)
        full = self.stat("hub.build.full").get("n", 0)
        hub.touch()
        self.f.now += statehub.COALESCE + statehub.BUILD_GAP_MAX + 0.1
        hub.step()
        self.assertEqual(self.stat("hub.build.full").get("n", 0), full + 1)

    def test_the_light_build_is_counted_from_the_clock_rows_and_not_from_other_builds(self) -> None:
        hub = self.make()
        self.f.now += statehub.LIGHT_EVERY - 5
        hub.touch("t00", walk=False, urgent=False)  # a routine build: it does not stand for the light build
        hub.step()
        self.f.now += statehub.ROUTINE_EVERY + 1
        hub.step()
        clock = [names for names, _tick in self.pieces if names & {"c%02d" % at for at in range(10)}]
        self.assertTrue(clock)  # the clock rows were built once LIGHT_EVERY had passed since they were last built

    def test_who_names_nobody_is_in_the_meter(self) -> None:
        hub = self.make()
        hub.touch()
        hub.touch("ghost")
        self.assertEqual(self.stat("hub.touch.all.unnamed").get("n"), 1)
        self.assertEqual(self.stat("hub.touch.all.new").get("n"), 1)


class TailMarkTests(LightSliceTests):
    """1.9.x step 52: when only the last part of the general mark moved (what the answer shows besides the rows), the hub builds it as a part build of no row, and no task's mark moves."""

    def test_the_last_part_of_the_general_mark_is_a_part_build_of_no_row(self) -> None:
        general = [("x", "ok", (), (1, 2, 3))]
        hub = Hub(lambda: dict(self.f.build(), _aux={}), marks=lambda: {"": general[0]}, clock=self.f.clock)
        hub.part = self.part
        hub.step()
        self.hub = hub
        self.pieces.clear()
        every = hub.mark("t00")
        general[0] = ("x", "ok", (), (2, 2, 3))
        self.f.now += statehub.MARKS_EVERY + 0.01
        hub.step()
        self.f.now += statehub.COALESCE + 0.01
        hub.step()
        self.assertEqual([names for names, _tick in self.pieces], [{statehub.TAIL}])
        self.assertEqual(hub.mark("t00"), every)  # no task's mark moved
        self.assertEqual(self.stat("hub.marks.tail").get("n"), 1)
        full = self.stat("hub.build.full").get("n", 0)
        general[0] = ("y", "ok", (), (2, 2, 3))  # the first part moved: every row may differ
        self.f.now += statehub.MARKS_EVERY + 0.01
        hub.step()
        self.assertNotEqual(hub.mark("t00"), every)
        self.assertEqual(self.stat("hub.marks.all.0").get("n"), 1)


class DeadlineTests(unittest.TestCase):
    """1.9.x step 52: a row that changes by the clock alone is built when its time comes, one row, and not at the next light build; a board that is quiet after a busy one has nothing left to find."""

    def setUp(self) -> None:
        self.now = 1000.0
        self.addCleanup(meter.enable, False)
        quiet = mock.patch.object(statehub, "trouble", lambda what: None)
        quiet.start()
        self.addCleanup(quiet.stop)
        meter.enable(True)
        self.due: Dict[str, float] = {}
        self.built: List[Any] = []

    def clock(self) -> float:
        return self.now

    def row(self, name: str) -> Dict[str, Any]:
        at = self.due.get(name)
        return {"name": name, "state": "working" if at is not None and self.now < at else "quiet"}

    def build(self) -> Dict[str, Any]:
        return {"rows": [self.row(n) for n in ("a", "b", "c")], "_aux": {"rows": {n: {} for n in "abc"}}}

    def part(self, names: Any, tick: bool, snap: Dict[str, Any], aux: Any) -> Any:
        self.built.append((self.now, set(names)))
        self.now += 0.3
        rows = [self.row(n) if n in names else dict(snap["rows"][n]) for n in snap["order"]]
        return {"rows": rows, "_aux": {"rows": {n: ({"due": self.due[n]} if n in self.due and self.now < self.due[n] else {}) for n in "abc"}}}

    def make(self) -> Hub:
        hub = Hub(self.build, clock=self.clock, wall=self.clock)
        hub.part = self.part
        hub.deadlines = lambda aux: {n: e["due"] for n, e in aux["rows"].items() if "due" in e}
        hub.step()
        return hub

    def test_a_row_is_built_when_its_time_comes_without_a_touch_or_a_light_build(self) -> None:
        self.due = {"a": 1010.0, "b": 1017.0}
        hub = self.make()
        hub.touch("a", walk=False)  # the part build that tells the hub the times (a build of everything leaves none here)
        hub.touch("b", walk=False)
        self.built.clear()
        seen = {}
        while self.now < 1040.0:
            self.now += 0.1
            hub.step()
            for name in ("a", "b"):
                if name not in seen and hub.current()["rows"][name]["state"] == "quiet":
                    seen[name] = self.now
        self.assertLessEqual(seen["a"], 1010.0 + 1.0 + statehub.COALESCE + 0.6)  # by its time and not at the light build 30 s on
        self.assertLessEqual(seen["b"], 1017.0 + 1.0 + statehub.COALESCE + 0.6)
        self.assertEqual({tuple(sorted(names)) for at, names in self.built if names and at >= 1005.0}, {("a",), ("b",)})  # one row each

    def test_a_deadline_that_has_passed_is_not_fired_again_at_once(self) -> None:
        self.due = {"a": 900.0}
        hub = self.make()
        hub.deadlines = lambda aux: {"a": 900.0}  # a row that stays due: it would loop without the least wait
        for _ in range(60):
            self.now += 0.1
            hub.step()
        fired = [at for at, names in self.built if names == {"a"}]
        self.assertTrue(all(b - a >= 2.0 for a, b in zip(fired, fired[1:])))
        self.assertGreaterEqual(meter_count("hub.deadline")[0], 1)


class FirstBuildTests(unittest.TestCase):
    """1.9.x step 52: the first build in two steps: the rows that matter are published first, then everything."""

    def setUp(self) -> None:
        self.now = 1000.0
        self.addCleanup(meter.enable, False)
        meter.enable(True)
        self.calls: List[str] = []

    def clock(self) -> float:
        return self.now

    def test_the_open_rows_come_first_with_nothing_unconfirmed_and_everything_follows(self) -> None:
        def build() -> Dict[str, Any]:
            self.calls.append("full")
            return {"rows": [{"name": "o1", "w": 1, "warn": [{"rule": "cost"}]}, {"name": "o2", "w": 1, "warn": []}, {"name": "c1", "w": 1, "warn": []}], "hidden": 0, "_aux": {"rows": {}}}

        def first() -> Dict[str, Any]:
            self.calls.append("first")
            return {"rows": [{"name": "o1", "w": 1, "warn": []}, {"name": "o2", "w": 1, "warn": []}], "hidden": 0}  # the cost rule needs the closed tasks: no warning is drawn yet

        hub = Hub(build, clock=self.clock)
        hub.first_build = first
        snap = hub.current()
        self.assertEqual((self.calls, list(snap["rows"])), (["first"], ["o1", "o2"]))
        self.assertEqual([snap["rows"][name]["warn"] for name in ("o1", "o2")], [[], []])
        self.assertEqual(hub.compare(), [])  # the first snapshot is partial: the check has nothing to compare
        self.now += statehub.BUILD_GAP_MAX + 1
        hub.step()
        self.assertEqual(self.calls, ["first", "full"])
        rows = hub.current()["rows"]
        self.assertEqual(list(rows), ["o1", "o2", "c1"])
        self.assertEqual((rows["o1"]["v"], rows["o2"]["v"], rows["c1"]["v"]), (2, 1, 1))  # o1 gets its confirmed warning (a new number); o2 did not change
        self.assertEqual(rows["o1"]["warn"], [{"rule": "cost"}])
        self.assertEqual(hub.compare(), [])
        self.assertFalse(hub._incomplete)  # noqa: SLF001

    def test_the_page_is_told_the_snapshot_is_partial_until_everything_lands(self) -> None:
        def build() -> Dict[str, Any]:
            return {"rows": [{"name": "o1"}, {"name": "c1"}], "hidden": 0, "_aux": {"rows": {}}}

        hub = Hub(build, clock=self.clock)
        hub.first_build = lambda: {"rows": [{"name": "o1"}], "hidden": 0}
        self.assertTrue(hub.current()["extra"]["partial"])
        self.assertTrue(hub.answer()["partial"])
        self.now += statehub.BUILD_GAP_MAX + 1
        hub.step()
        self.assertNotIn("partial", hub.current()["extra"])
        event = hub.since(0, hub.epoch)[-1]
        self.assertIsNone(event["extra"]["partial"])  # told to the page as null: it stops saying it

    def test_a_partial_snapshot_that_is_never_completed_is_compared_after_a_time_and_the_skips_are_counted(self) -> None:
        def build() -> Dict[str, Any]:
            return {"rows": [{"name": "o1"}, {"name": "c1"}], "hidden": 0, "_aux": {"rows": {}}}

        hub = Hub(build, clock=self.clock)
        hub.first_build = lambda: {"rows": [{"name": "o1"}], "hidden": 0}
        hub.current()
        hub._retry_at = 1e9  # noqa: SLF001 - the builds of everything keep failing
        self.assertEqual((hub.compare(), hub.compare(), hub.incomplete_skips), ([], [], 2))
        checker = statehub.Checker(hub, 5.0)
        checker.round()
        self.assertEqual(checker.info()["skipped"], 3)
        self.now += statehub.INCOMPLETE_MAX_S + 1
        found = hub.compare()
        self.assertIn({"task": "c1", "field": "(missing)"}, found)  # what is still missing is a difference now (and the page was still told "partial")
        self.assertIn({"task": "", "field": "partial"}, found)

    def test_a_first_build_that_fails_is_a_build_of_everything(self) -> None:
        def first() -> Dict[str, Any]:
            raise RuntimeError("boom")

        hub = Hub(lambda: {"rows": [{"name": "o1"}], "_aux": {}}, clock=self.clock)
        hub.first_build = first
        with mock.patch.object(statehub, "trouble", lambda what: None):
            self.assertEqual(list(hub.current()["rows"]), ["o1"])
        self.assertFalse(hub._incomplete)  # noqa: SLF001


class TwoLooksTests(unittest.TestCase):
    def run_looks(self, hub: Scripted, **kw: Any) -> List[Dict[str, str]]:
        return statehub.two_looks(hub, sleep=hub.sleep, clock=hub.clock, **kw)

    def test_no_difference_is_one_look(self) -> None:
        hub = Scripted([[]])
        self.assertEqual(self.run_looks(hub), [])
        self.assertEqual(hub.compares, 1)

    def test_a_difference_gone_at_the_second_look_does_not_count(self) -> None:
        hub = Scripted([[{"task": "a", "field": "stage"}], []])
        self.assertEqual(self.run_looks(hub), [])
        self.assertEqual(hub.compares, 2)

    def test_a_difference_in_both_counts_once_and_only_what_stays(self) -> None:
        stays = {"task": "a", "field": "stage"}
        hub = Scripted([[stays, {"task": "b", "field": "todo"}], [stays, {"task": "c", "field": "x"}]])
        self.assertEqual(self.run_looks(hub), [stays])

    def test_it_waits_at_least_two_seconds_and_for_a_build(self) -> None:
        hub = Scripted([[{"task": "a", "field": "f"}], [{"task": "a", "field": "f"}]], rebuild_at=5.0)
        self.run_looks(hub)
        self.assertGreaterEqual(hub.now, 5.0)
        quick = Scripted([[{"task": "a", "field": "f"}], []], rebuild_at=0.0)
        self.run_looks(quick)
        self.assertGreaterEqual(quick.now, statehub.LOOK_GAP)
        self.assertLess(quick.now, statehub.LOOK_GAP + 0.5)

    def test_it_never_waits_over_ten_seconds(self) -> None:
        hub = Scripted([[{"task": "a", "field": "f"}], []], rebuild_at=1e9)
        self.run_looks(hub)
        self.assertGreaterEqual(hub.now, statehub.LOOK_MAX)
        self.assertLess(hub.now, statehub.LOOK_MAX + 0.5)

    def test_a_stop_in_the_wait_gives_nothing(self) -> None:
        hub = Scripted([[{"task": "a", "field": "f"}], [{"task": "a", "field": "f"}]], rebuild_at=1e9)
        self.assertEqual(self.run_looks(hub, stop=lambda: hub.now > 1.0), [])
        self.assertEqual(hub.compares, 1)

    def test_the_variable_range(self) -> None:
        for value, want in (("5", 5.0), ("3600", 3600.0), (" 60 ", 60.0), ("4", None), ("3601", None), ("", None), ("x", None), (None, None)):
            self.assertEqual(statehub.compare_every(value), want, value)


class TroubleTests(unittest.TestCase):
    def test_a_failed_step_goes_to_the_terminal_with_its_traceback(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            try:
                raise ValueError("boom")
            except ValueError:
                statehub.trouble("statehub build failed")
        self.assertIn("statehub build failed", err.getvalue())
        self.assertIn("ValueError: boom", err.getvalue())

    def test_a_closed_terminal_does_not_raise(self) -> None:
        class Closed:
            def write(self, text: str) -> None:
                raise OSError("closed")

        with mock.patch.object(statehub.sys, "stderr", Closed()):
            statehub.trouble("statehub step failed")


class CheckerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.f = Fake()
        self.addCleanup(meter.enable, False)
        meter.enable(True)
        quiet = mock.patch.object(statehub, "trouble", lambda what: None)  # the builds that raise on purpose print a traceback
        quiet.start()
        self.addCleanup(quiet.stop)

    def count(self, name: str) -> int:
        for row in meter.snapshot().get("rows", []):
            if row.get("name") == name:
                return int(row.get("n", 0))
        return 0

    def threads(self) -> int:
        return sum(1 for thread in threading.enumerate() if thread.name == "hubcompare")

    def test_a_stale_row_counts_once_with_task_and_field_and_the_line_has_names_only(self) -> None:
        hub = self.f.hub()
        self.f.rows[1]["stage"] = "secret words of a person"  # memory still says "run"
        self.f.rows[0]["waited_s"] = 500  # a time field: never counts
        lines: List[str] = []
        checker = statehub.Checker(hub, 5.0, lines.append)
        with mock.patch.object(statehub, "LOOK_GAP", 0.0), mock.patch.object(statehub, "LOOK_MAX", 0.2):
            found = checker.round()
        self.assertEqual(found, [{"task": "b", "field": "stage"}])
        self.assertEqual(lines, ["hub compare: 1 fields differ: b:stage"])
        self.assertNotIn("secret", lines[0])
        self.assertEqual(self.count("hub.mismatch"), 1)
        self.assertEqual(self.count("hub.compare"), 1)
        info = checker.info()
        self.assertEqual((info["rounds"], info["mismatch_rounds"], info["last"]), (1, 1, [{"task": "b", "field": "stage"}]))
        self.assertGreater(info["at"], 0)

    def test_the_line_names_ten_pairs_at_most(self) -> None:
        found = [{"task": "t%d" % i, "field": "f"} for i in range(14)]
        line = statehub.mismatch_line(found)
        self.assertTrue(line.startswith("hub compare: 14 fields differ: t0:f, t1:f"))
        self.assertEqual(line.count(":f"), 10)
        self.assertNotIn("t10:f", line)

    def test_a_clean_round_is_counted_and_not_logged(self) -> None:
        hub = self.f.hub()
        lines: List[str] = []
        checker = statehub.Checker(hub, 5.0, lines.append)
        self.assertEqual(checker.round(), [])
        self.assertEqual((checker.info()["rounds"], checker.info()["mismatch_rounds"], lines), (1, 0, []))
        self.assertEqual(self.count("hub.mismatch"), 0)
        self.assertEqual(self.count("hub.compare"), 1)

    def test_a_compare_that_raises_breaks_nothing(self) -> None:
        hub = self.f.hub()
        self.f.fail = True
        checker = statehub.Checker(hub, 5.0)
        self.assertEqual(checker.round(), [])

    def test_the_thread_runs_rounds_and_stops_with_stop(self) -> None:
        hub = self.f.hub()
        before = self.threads()
        checker = statehub.Checker(hub, 0.01)
        checker.start()
        deadline = time.time() + 5
        while checker.info()["rounds"] < 2 and time.time() < deadline:
            time.sleep(0.01)
        self.assertGreaterEqual(checker.info()["rounds"], 2)
        self.assertEqual(self.threads(), before + 1)
        checker.stop()
        self.assertEqual(self.threads(), before)

    def test_a_compare_and_a_build_never_run_the_build_twice_at_once(self) -> None:
        inside, worst, mark = [0], [0], threading.Lock()

        def build() -> Dict[str, Any]:
            with mark:
                inside[0] += 1
                worst[0] = max(worst[0], inside[0])
            time.sleep(0.02)
            with mark:
                inside[0] -= 1
            return {"rows": [{"name": "a", "n": 1}]}

        hub = Hub(build)
        hub.step()
        stop = threading.Event()

        def refresh() -> None:
            while not stop.is_set():
                hub.touch()
                hub._refresh(time.monotonic())  # noqa: SLF001 - what the refresher does

        worker = threading.Thread(target=refresh, daemon=True)
        worker.start()
        for _ in range(8):
            hub.compare()
        stop.set()
        worker.join(3)
        self.assertEqual(worst[0], 1)

    def test_readers_do_not_wait_for_a_build_that_compare_holds(self) -> None:
        gate, entered = threading.Event(), threading.Event()
        calls = [0]

        def build() -> Dict[str, Any]:
            calls[0] += 1
            if calls[0] == 2:
                entered.set()
                gate.wait(3)
            return {"rows": [{"name": "a", "n": 1}]}

        hub = Hub(build)
        hub.step()
        worker = threading.Thread(target=hub.compare, daemon=True)
        worker.start()
        self.assertTrue(entered.wait(3))
        began = time.monotonic()
        hub.current()
        hub.answer()
        self.assertLess(time.monotonic() - began, 0.5)
        gate.set()
        worker.join(3)



class DormantTests(unittest.TestCase):
    """1.9.2 (P3): a task nobody touched for `dormant_after` seconds rests: the hub says so (`dormant()`), the board looks at none of its files but the sweep; whatever names the task wakes it."""

    AFTER = 60.0

    def setUp(self) -> None:
        self.f = Fake()
        self.f.rows = [{"name": "a", "status": "open"}, {"name": "b", "status": "open"}, {"name": "c", "status": "closed"}, {"name": "p", "status": "open", "paused_since": "2026-12-02T10:00:00+00:00"}]
        self.addCleanup(meter.enable, False)
        quiet = mock.patch.object(statehub, "trouble", lambda what: None)
        quiet.start()
        self.addCleanup(quiet.stop)
        meter.enable(True)

    def make(self, **kw: Any) -> Hub:
        hub = self.f.hub(**kw)
        hub.dormant_after = self.AFTER
        return hub

    def later(self, hub: Hub, seconds: float) -> None:
        self.f.now += seconds
        hub.step()

    def test_no_setting_no_task_rests(self) -> None:
        hub = self.f.hub()
        self.f.now += 100000
        self.assertEqual(hub.dormant(), frozenset())

    def test_an_open_task_nobody_touched_rests_after_the_time_and_closed_and_paused_ones_are_not_named(self) -> None:
        hub = self.make()
        self.f.now += self.AFTER - 1
        self.assertEqual(hub.dormant(), frozenset())
        self.f.now += 2
        self.assertEqual(hub.dormant(), frozenset({"a", "b"}))

    def test_a_touch_of_one_task_wakes_that_task_only_and_it_rests_again_after_the_time(self) -> None:
        hub = self.make()
        self.f.now += self.AFTER + 1
        hub.touch("a")
        self.later(hub, statehub.COALESCE + 0.01)
        self.assertEqual(hub.dormant(), frozenset({"b"}))
        self.f.now += self.AFTER
        self.assertEqual(hub.dormant(), frozenset({"a", "b"}))

    def test_a_task_the_board_says_is_awake_or_has_a_deadline_does_not_rest(self) -> None:
        hub = self.make()
        hub.awake = lambda snap: ["a"]
        hub.deadlines = lambda aux: {}
        self.f.now += self.AFTER + 1
        self.assertEqual(hub.dormant(), frozenset({"b"}))
        hub.awake = None
        hub._aux = {"rows": {"b": {"due": self.f.now + 5}}}  # noqa: SLF001
        hub.deadlines = lambda aux: {n: e["due"] for n, e in aux["rows"].items() if "due" in e}
        self.assertEqual(hub.dormant(), frozenset({"a"}))

    def test_a_change_nobody_could_name_has_been_heard_by_every_task(self) -> None:
        hub = self.make()
        self.f.now += self.AFTER + 1
        self.assertEqual(len(hub.dormant()), 2)
        hub.touch()
        self.later(hub, statehub.COALESCE + 0.01)
        self.assertEqual(hub.dormant(), frozenset())

    def test_the_boards_general_mark_wakes_nobody(self) -> None:
        general = [1]
        hub = self.f.hub(marks=lambda: {"": (general[0],)})
        hub.dormant_after = self.AFTER
        self.f.now += self.AFTER + 1
        general[0] = 2  # the link's status or the size measure moved: nothing of a task
        self.later(hub, 0.3)
        self.assertEqual(hub.dormant(), frozenset({"a", "b"}))

    def test_a_mark_of_one_task_wakes_it(self) -> None:
        pulse = [0]
        hub = self.f.hub(marks=lambda: {"": (0,), "a": pulse[0]})  # the chat of task a: the host says it is busy
        hub.dormant_after = self.AFTER
        self.f.now += self.AFTER + 1
        pulse[0] = 1
        self.later(hub, 0.3)
        self.assertEqual(hub.dormant(), frozenset({"b"}))

    def test_a_change_waiting_to_be_built_is_not_rest(self) -> None:
        hub = self.make()
        self.f.now += self.AFTER + 1
        hub.touch("b", urgent=False)  # routine: gathered, not built yet
        self.assertNotIn("b", hub.dormant())

    def test_a_page_opening_a_task_reads_it_once_and_counts_as_heard_of(self) -> None:
        hub = self.make()
        self.f.now += self.AFTER + 1
        calls = self.f.calls
        self.assertTrue(hub.wake("a"))
        self.later(hub, statehub.ROUTINE_EVERY + 0.5)
        self.assertGreater(self.f.calls, calls)  # one read of the dormant task
        self.assertEqual(hub.dormant(), frozenset({"b"}))
        self.assertFalse(hub.wake("a"))  # awake already: nothing to read
        self.assertFalse(hub.wake(""))
        self.assertEqual(self.count("hub.dormant.woken"), 1)

    def count(self, name: str) -> int:
        for row in meter.snapshot().get("rows", []):
            if row.get("name") == name:
                return int(row.get("n", 0))
        return 0

    def test_the_setting_may_be_a_function_and_one_that_raises_means_no_rest(self) -> None:
        hub = self.f.hub()
        hub.dormant_after = lambda: 10.0
        self.f.now += 11
        self.assertEqual(len(hub.dormant()), 2)
        hub.dormant_after = lambda: 1 / 0
        self.assertEqual(hub.dormant(), frozenset())

    def test_a_board_function_that_raises_leaves_everything_awake(self) -> None:
        hub = self.make()
        hub.awake = lambda snap: 1 / 0
        self.f.now += self.AFTER + 1
        self.assertEqual(hub.dormant(), frozenset())

    def test_scan_info_says_how_many_rest(self) -> None:
        hub = self.make()
        self.f.now += self.AFTER + 1
        self.assertEqual(hub.scan_info()["dormant"], 2)

    # ---- the sweep: the net for a hand edit of a task that rests, or whose changes are told
    def sweep_case(self) -> Any:
        folder = tempfile.mkdtemp()
        paths = {name: os.path.join(folder, name) for name in ("a.json", "a.md", "b.json")}
        for path in paths.values():
            with open(path, "w") as handle:
                handle.write("1")
        hub = self.make(watch=lambda: {paths["a.json"]: ("a", statehub.SWEEP), paths["a.md"]: ("a", statehub.SWEEP), paths["b.json"]: "b"})
        return hub, paths

    def test_a_sweep_path_is_looked_at_at_the_sweep_pace_and_a_fast_one_every_time(self) -> None:
        with mock.patch.dict(os.environ, {"HARNESS_HUB_SWEEP": "20"}):
            hub, paths = self.sweep_case()
            stats: List[str] = []
            real = os.stat

            def spy(path: Any, *args: Any, **kw: Any) -> Any:
                stats.append(str(path))
                return real(path, *args, **kw)

            with mock.patch.object(os, "stat", spy):
                for _ in range(8):  # 24 s of looks, three seconds apart
                    self.later(hub, statehub.WATCH_EVERY + 0.01)
            self.assertEqual(len([path for path in stats if path == paths["b.json"]]), 8)
            self.assertEqual(len([path for path in stats if path == paths["a.json"]]), 1)  # its turn came once in 24 s

    def test_a_hand_edit_of_a_swept_path_is_seen_at_the_sweep_and_marks_that_task_only(self) -> None:
        with mock.patch.dict(os.environ, {"HARNESS_HUB_SWEEP": "20"}):
            hub, paths = self.sweep_case()
            for _ in range(8):  # past the first turn: the baseline
                self.later(hub, statehub.WATCH_EVERY + 0.01)
            a, b = hub.mark("a"), hub.mark("b")
            with open(paths["a.md"], "w") as handle:
                handle.write("edited by hand")
            self.later(hub, statehub.WATCH_EVERY + 0.01)
            self.assertEqual(hub.mark("a"), a)  # not its turn yet
            for _ in range(8):
                self.later(hub, statehub.WATCH_EVERY + 0.01)
            self.assertEqual((hub.mark("a"), hub.mark("b")), (a + 1, b))
            self.assertNotIn("a", hub.dormant())  # it has been heard of

    def test_a_path_that_goes_off_is_not_looked_at_and_its_leaving_the_fast_list_is_no_move(self) -> None:
        folder = tempfile.mkdtemp()
        log = os.path.join(folder, "a.log")
        with open(log, "w") as handle:
            handle.write("1")
        tier = ["a"]
        hub = self.make(watch=lambda: {log: tier[0] if tier[0] == "a" else ("a", statehub.OFF)})
        a = hub.mark("a")
        tier[0] = "off"  # the task rests: its log is kept, unlooked
        stats: List[str] = []
        real = os.stat

        def spy(path: Any, *args: Any, **kw: Any) -> Any:
            stats.append(str(path))
            return real(path, *args, **kw)

        with mock.patch.object(os, "stat", spy):
            for _ in range(3):
                self.later(hub, statehub.WATCH_EVERY + 0.01)
        self.assertEqual((hub.mark("a"), [path for path in stats if path == log]), (a, []))
        with open(log, "w") as handle:  # a hook process wrote it meanwhile
            handle.write("222")
        tier[0] = "a"  # the task woke: the log is looked at again, and the change shows
        self.later(hub, statehub.WATCH_EVERY + 0.01)
        self.assertEqual(hub.mark("a"), a + 1)

    def test_the_sweep_pace_is_fifteen_minutes_unless_a_test_says_otherwise(self) -> None:
        self.assertEqual(statehub.sweep_every(), 900.0)
        with mock.patch.dict(os.environ, {"HARNESS_HUB_SWEEP": "x"}):
            self.assertEqual(statehub.sweep_every(), 900.0)
        with mock.patch.dict(os.environ, {"HARNESS_HUB_SWEEP": "0"}):
            self.assertEqual(statehub.sweep_every(), 1.0)


class SameOrderTests(unittest.TestCase):
    """1.9.x: the checker's test of the order. Two builds a second apart may put two rows whose waits are less than a second apart in either order: that is no difference."""

    def rows(self, **waits: Any) -> Dict[str, Dict[str, Any]]:
        return {name: {"name": name, "state": state, "waited_s": wait} for name, (state, wait) in waits.items()}

    def test_the_same_order_is_the_same(self) -> None:
        self.assertTrue(statehub.same_order(["a", "b"], ["a", "b"], self.rows(a=("waiting", 10), b=("waiting", 5))))

    def test_two_waits_a_second_apart_may_change_places(self) -> None:
        fresh = self.rows(a=("waiting", 11), b=("waiting", 10), c=("working", None))
        self.assertTrue(statehub.same_order(["a", "b", "c"], ["b", "a", "c"], fresh))

    def test_two_waits_further_apart_may_not(self) -> None:
        fresh = self.rows(a=("waiting", 12), b=("waiting", 10))
        self.assertFalse(statehub.same_order(["a", "b"], ["b", "a"], fresh))

    def test_two_states_may_not_and_neither_may_a_row_with_no_wait(self) -> None:
        self.assertFalse(statehub.same_order(["a", "b"], ["b", "a"], self.rows(a=("waiting", 10), b=("working", 10))))
        self.assertFalse(statehub.same_order(["a", "b"], ["b", "a"], self.rows(a=("working", None), b=("working", None))))

    def test_a_long_build_widens_what_counts_as_close(self) -> None:
        fresh = self.rows(a=("waiting", 13), b=("waiting", 10))
        self.assertFalse(statehub.same_order(["a", "b"], ["b", "a"], fresh, 1))
        self.assertTrue(statehub.same_order(["a", "b"], ["b", "a"], fresh, 3))  # a build of 2 s: a row read last has waited up to 2 s more

    def test_other_rows_are_a_difference(self) -> None:
        self.assertFalse(statehub.same_order(["a", "b"], ["a", "c"], self.rows(a=("waiting", 10), b=("waiting", 10), c=("waiting", 10))))


class DormantMoonTests(unittest.TestCase):
    """1.9.2 (P3, the moon): a resting task's row says so (`dormant`, `dormant_since`), from what the hub already holds in memory. The state and the wait count are not touched; the flag is no difference the scan counts."""

    AFTER = 60.0

    def setUp(self) -> None:
        self.f = Fake()
        self.f.rows = [{"name": "a", "status": "open", "state": "waiting", "waited_s": 5}, {"name": "b", "status": "open", "state": "waiting", "waited_s": 7}, {"name": "c", "status": "closed", "state": "closed"},
                       {"name": "p", "status": "open", "state": "paused", "paused_since": "2026-12-02T10:00:00+00:00"}]
        self.addCleanup(meter.enable, False)
        quiet = mock.patch.object(statehub, "trouble", lambda what: None)
        quiet.start()
        self.addCleanup(quiet.stop)
        meter.enable(True)

    def part(self, names: Any, tick: bool, snap: Dict[str, Any], aux: Any) -> Any:
        return dict(self.f.extra, rows=[dict(row) for row in snap["rows"].values()], _aux={"computed": len(names)})  # the rows as held (the flag is the hub's, put on at the publish)

    def make(self) -> Hub:
        hub = Hub(lambda: dict(self.f.build(), _aux={"full": True}), clock=self.f.clock)
        hub.part = self.part
        hub.dormant_after = self.AFTER
        hub.step()
        return hub

    def later(self, hub: Hub, seconds: float) -> None:
        self.f.now += seconds
        hub.step()

    def test_no_row_carries_the_flag_before_the_time_and_closed_and_paused_ones_never(self) -> None:
        hub = self.make()
        self.later(hub, self.AFTER - 1)
        self.assertTrue(all("dormant" not in row and "dormant_since" not in row for row in hub.current()["rows"].values()))
        self.later(hub, statehub.LIGHT_EVERY + 1)  # the clock's build, with the minute over
        rows = hub.current()["rows"]
        self.assertEqual({name for name, row in rows.items() if row.get("dormant")}, {"a", "b"})
        self.assertNotIn("dormant", rows["c"])
        self.assertNotIn("dormant", rows["p"])

    def test_the_flag_comes_with_the_clock_build_alone_and_says_since_when(self) -> None:
        hub = self.make()
        before = hub.current()["seq"]
        self.later(hub, self.AFTER + statehub.LIGHT_EVERY + 1)
        row = hub.current()["rows"]["a"]
        self.assertTrue(row["dormant"])
        stamp = datetime.datetime.strptime(row["dormant_since"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
        spent = (datetime.datetime.now(datetime.timezone.utc) - stamp).total_seconds()
        self.assertTrue(0 <= spent <= statehub.LIGHT_EVERY + 5, spent)  # it began to rest at AFTER, about a light build ago
        self.assertGreater(hub.current()["seq"], before)
        self.assertEqual([event for event in hub.since(before, hub.epoch) if event.get("put")][0]["put"]["a"]["dormant"], True)  # a page gets it as an ordinary row event

    def test_the_state_and_the_wait_count_of_a_resting_row_are_the_ones_it_had(self) -> None:
        hub = self.make()
        was = {name: dict(row) for name, row in hub.current()["rows"].items()}
        self.later(hub, self.AFTER + statehub.LIGHT_EVERY + 1)
        now = hub.current()["rows"]["a"]
        for field in ("state", "waited_s", "status", "name"):
            self.assertEqual(now[field], was["a"][field], field)

    def test_a_touch_takes_the_flag_off_and_it_comes_back_after_the_time(self) -> None:
        hub = self.make()
        self.later(hub, self.AFTER + statehub.LIGHT_EVERY + 1)
        v = hub.current()["rows"]["a"]["v"]
        hub.touch("a")
        self.later(hub, statehub.COALESCE + 0.01)
        row = hub.current()["rows"]["a"]
        self.assertNotIn("dormant", row)
        self.assertNotIn("dormant_since", row)
        self.assertEqual(row["v"], v + 1)
        self.assertTrue(hub.current()["rows"]["b"]["dormant"])  # the other one still rests
        self.later(hub, self.AFTER + statehub.LIGHT_EVERY + 1)
        self.assertTrue(hub.current()["rows"]["a"]["dormant"])

    def test_a_row_that_keeps_resting_is_not_made_again(self) -> None:
        hub = self.make()
        self.later(hub, self.AFTER + statehub.LIGHT_EVERY + 1)
        v, seq = hub.current()["rows"]["a"]["v"], hub.current()["seq"]
        self.later(hub, statehub.LIGHT_EVERY + 1)
        self.assertEqual(hub.current()["rows"]["a"]["v"], v)  # the stamp is the same: no new event for the row
        self.assertEqual([event for event in (hub.since(seq, hub.epoch) or []) if "a" in (event.get("put") or {}) and event["put"]["a"].get("v") != v], [])

    def test_the_flag_is_no_difference_for_the_scan_or_the_check_against_the_files(self) -> None:
        hub = self.make()
        self.f.now += self.AFTER + 1
        changed, structural = hub._publish(self.f.build(), self.f.now)  # noqa: SLF001
        self.assertEqual((changed, structural), (set(), set()))  # the flag moved the rows, and that is not what the scan counts as a difference
        self.assertTrue(hub.current()["rows"]["a"]["dormant"])
        self.assertEqual(hub.compare(), [])  # a build from the files has no moon, and the check does not say it differs

    def test_a_board_function_that_cannot_be_asked_puts_no_flag(self) -> None:
        hub = self.make()
        hub.awake = lambda snap: 1 / 0
        self.later(hub, self.AFTER + statehub.LIGHT_EVERY + 1)
        self.assertTrue(all("dormant" not in row for row in hub.current()["rows"].values()))

    def test_no_setting_no_flag(self) -> None:
        hub = self.make()
        hub.dormant_after = 0
        self.later(hub, 100000)
        self.assertTrue(all("dormant" not in row for row in hub.current()["rows"].values()))


if __name__ == "__main__":
    unittest.main()
