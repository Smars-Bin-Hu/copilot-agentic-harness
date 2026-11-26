"""1.9.x: the state hub (modules/task/statehub.py): numbered events, row versions, the clock and the wait driven by the test."""

from __future__ import annotations

import logging
import os
import tempfile
import threading
import unittest
from typing import Any, Dict, List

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
        logging.disable(logging.CRITICAL)  # the builds that raise on purpose log a traceback
        self.addCleanup(logging.disable, logging.NOTSET)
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
        self.assertEqual({k: v for k, v in answer.items() if k != "rows"}, {k: v for k, v in built.items() if k != "rows"})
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


if __name__ == "__main__":
    unittest.main()
