"""The meter of the board process (core/meter.py): counters, timed blocks, the last minute, the bound, watched counters, the no-op while off; a request
to the board's handler counted under the right name; /api/meter; the Board block of `harness speed`."""

from __future__ import annotations

import re
import time
import unittest
from pathlib import Path
from unittest import mock

import support  # noqa: F401 - puts the engine on the path

from core import meter, speed
from modules.task import boardserve
from test_boardserve import ServeCase


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class MeterCase(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = Clock()
        meter.enable(False)
        self.addCleanup(meter.enable, False)
        self.addCleanup(setattr, meter, "clock", meter.clock)
        meter.clock = self.clock
        meter.enable()

    def names(self) -> list:
        """The rows the test made: the `fc.` rows come from the file cache's counters, which may or may not exist."""
        return [row["name"] for row in meter.snapshot()["rows"] if not row["name"].startswith("fc.")]

    def row(self, name: str) -> dict:
        return next(row for row in meter.snapshot()["rows"] if row["name"] == name)


class CountTests(MeterCase):
    def test_add_counts_and_sums(self) -> None:
        meter.add("a", 0.5, 0.25)
        meter.add("a", 1.5, 0.75, n=2)
        found = self.row("a")
        self.assertEqual((found["n"], found["wall_ms"], found["cpu_ms"], found["max_ms"]), (3, 2000.0, 1000.0, 1500.0))
        self.assertEqual(found["min1"], {"n": 3, "wall_ms": 2000.0, "cpu_ms": 1000.0})

    def test_a_file_look_counts_under_fs_and_only_what_is_asked(self) -> None:
        meter.look("super")
        meter.look("super", 3)
        meter.look("version", 380)
        meter.look("request", 0)  # nothing looked at: no row
        self.assertEqual((self.row("fs.super")["n"], self.row("fs.version")["min1"]["n"]), (4, 380))
        self.assertNotIn("fs.request", self.names())
        self.assertEqual(self.row("fs.super")["wall_ms"], 0.0)  # a count, not a time

    def test_a_block_takes_the_looks_of_the_helpers_but_not_of_a_part_that_counts_for_itself(self) -> None:
        meter.look("cache")
        with meter.looking("hoststale"):
            meter.look("cache", 3)  # a helper everyone uses: counted as the block's
            meter.look("super", force=True)  # a part that counts for itself
            with meter.looking("version"):
                meter.look("rest")
            meter.look("rest")  # the outer block again
        meter.look("rest")
        got = {row["name"]: row["n"] for row in meter.snapshot()["rows"] if row["name"].startswith("fs.")}
        self.assertEqual(got, {"fs.cache": 1, "fs.hoststale": 4, "fs.super": 1, "fs.version": 1, "fs.rest": 1})

    def test_the_file_cache_and_the_tree_watch_count_their_stats(self) -> None:
        import tempfile

        from core import filecache, treewatch

        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "a.txt"
            target.write_text("x", encoding="utf-8")
            filecache.enable(True)
            self.addCleanup(filecache.enable, False)
            with filecache.one_pass():
                filecache.read_text(target)
            treewatch.signature(str(target))
        got = {row["name"]: row["n"] for row in meter.snapshot()["rows"] if row["name"].startswith("fs.")}
        self.assertEqual(got.get("fs.rest"), 1)
        self.assertGreaterEqual(got.get("fs.cache", 0), 1)  # one stat, and a read when the file cache is on

    def test_a_peak_is_the_longest_of_many_and_not_their_sum(self) -> None:
        meter.add("page.x", 0.5, n=5, peak=0.3)
        meter.add("page.x", 0.2, n=2, peak=0.1)
        row = self.row("page.x")
        self.assertEqual((row["n"], row["wall_ms"], row["max_ms"]), (7, 700.0, 300.0))
        self.assertEqual(self.row("page.x")["min1"]["n"], 7)

    def test_timed_records_wall_and_cpu_and_a_block_that_raises(self) -> None:
        with meter.timed("t"):
            time.sleep(0.02)
        with self.assertRaises(ValueError):
            with meter.timed("t"):
                raise ValueError("x")
        found = self.row("t")
        self.assertEqual(found["n"], 2)
        self.assertGreaterEqual(found["wall_ms"], 15.0)
        self.assertLess(found["cpu_ms"], found["wall_ms"])

    def test_the_shape(self) -> None:
        meter.add("a", 0.001)
        data = meter.snapshot()
        self.assertEqual(sorted(data), ["on", "rows", "since", "uptime_s"])
        self.assertTrue(data["on"])
        self.assertEqual(sorted(data["rows"][0]), ["cpu_ms", "max_ms", "min1", "n", "name", "wall_ms"])
        self.assertEqual(sorted(data["rows"][0]["min1"]), ["cpu_ms", "n", "wall_ms"])

    def test_rows_are_sorted_by_the_last_minute_wall_time(self) -> None:
        meter.add("small", 0.1)
        meter.add("big", 2.0)
        self.clock.now += 300
        meter.add("middle", 1.0)  # "big" and "small" are older than a minute now
        self.assertEqual(self.names(), ["middle", "big", "small"])


class WindowTests(MeterCase):
    def test_the_last_minute_drops_old_buckets(self) -> None:
        meter.add("a", 1.0, 0.5)
        self.clock.now += 30
        meter.add("a", 2.0, 1.0)
        self.assertEqual(self.row("a")["min1"], {"n": 2, "wall_ms": 3000.0, "cpu_ms": 1500.0})
        self.clock.now += 35  # the first add is a minute and more old, the second is not
        self.assertEqual(self.row("a")["min1"], {"n": 1, "wall_ms": 2000.0, "cpu_ms": 1000.0})
        self.clock.now += 100
        found = self.row("a")
        self.assertEqual(found["min1"]["n"], 0)
        self.assertEqual(found["n"], 2)  # the total stays

    def test_a_bucket_is_reused_after_the_window_passed(self) -> None:
        meter.add("a", 1.0)
        self.clock.now += 600
        meter.add("a", 1.0)
        self.assertEqual(self.row("a")["min1"]["n"], 1)
        self.assertLessEqual(len(meter._rows["a"][4]), meter.BUCKETS)


class BoundTests(MeterCase):
    def test_more_than_the_limit_goes_to_other(self) -> None:
        for number in range(meter.MAX_NAMES + 50):
            meter.add(f"n{number}", 0.001)
        rows = meter.snapshot()["rows"]
        self.assertLessEqual(len(rows), meter.MAX_NAMES)
        other = next(row for row in rows if row["name"] == "other")
        self.assertEqual(other["n"], 51)
        self.assertEqual(sum(row["n"] for row in rows), meter.MAX_NAMES + 50)
        meter.add("n0", 0.001)  # a name that is kept still counts under its own name
        self.assertEqual(self.row("n0")["n"], 2)


class WatchTests(MeterCase):
    def test_a_watched_counter_gives_its_total_and_the_growth_of_the_last_minute(self) -> None:
        value = {"n": 10}
        meter.watch("fc.stat", lambda: value["n"])
        self.clock.now += 10
        value["n"] = 25
        found = self.row("fc.stat")
        self.assertEqual((found["n"], found["min1"]["n"]), (25, 15))
        self.clock.now += 70
        value["n"] = 30
        self.row("fc.stat")
        self.clock.now += 10
        found = self.row("fc.stat")
        self.assertEqual((found["n"], found["min1"]["n"]), (30, 5))

    def test_a_reader_that_fails_is_left_out(self) -> None:
        def broken() -> int:
            raise RuntimeError("x")

        meter.watch("bad", lambda: 1)
        meter._watched["bad"] = (broken, meter._watched["bad"][1])
        self.assertEqual([name for name in self.names() if name == "bad"], [])

    def test_filecache_counts_are_watched_when_they_exist(self) -> None:
        from core import filecache

        with mock.patch.object(filecache, "counts", {"stat": 4, "hit": 3, "miss": 1, "pass_hit": 2}, create=True):
            meter.enable()
            names = {row["name"]: row["n"] for row in meter.snapshot()["rows"]}
        self.assertEqual({key: value for key, value in names.items() if key != "fc.primed"}, {"fc.stat": 4, "fc.hit": 3, "fc.miss": 1, "fc.pass_hit": 2})
        self.assertIn("fc.primed", names)  # step 52: the reads that took a text this process had just written


class OffTests(unittest.TestCase):
    def setUp(self) -> None:
        meter.enable(False)

    def test_everything_is_a_no_op_while_off(self) -> None:
        self.assertFalse(meter.enabled())
        meter.add("a", 1.0)
        meter.look("super", 5)
        meter.watch("w", lambda: 1)
        with meter.timed("t"):
            pass
        self.assertIs(meter.timed("x"), meter.timed("y"))  # one shared object: nothing is made per call
        self.assertEqual(meter.snapshot(), {"on": False, "since": 0, "uptime_s": 0.0, "rows": []})
        self.assertEqual(meter._rows, {})
        self.assertEqual(meter._watched, {})

    def test_enable_starts_from_zero(self) -> None:
        meter.enable()
        self.addCleanup(meter.enable, False)
        meter.add("a")
        meter.enable()
        self.assertEqual([row for row in meter.snapshot()["rows"] if not row["name"].startswith("fc.")], [])


class NameTests(unittest.TestCase):
    def test_request_names(self) -> None:
        known = frozenset(("/api/board", "/api/meter"))
        name = lambda method, path: meter.request_name(method, path, known)  # noqa: E731
        self.assertEqual(name("GET", "/"), "http GET /")
        self.assertEqual(name("GET", "/board.html"), "http GET /")
        self.assertEqual(name("GET", "/task/my-secret-task"), "http GET /task/*")
        self.assertEqual(name("GET", "/asset/abc.js"), "http GET /asset/*")
        self.assertEqual(name("GET", "/tasks/x/report.html"), "http GET /tasks/*/report.html")
        self.assertEqual(name("GET", "/nothing/here"), "http GET other")
        self.assertEqual(name("POST", "/api/board"), "http POST /api/board")
        self.assertEqual(name("POST", "/api/unknown-thing"), "http POST other")

    def test_the_known_post_paths_cover_the_handler(self) -> None:
        source = Path(boardserve.__file__).read_text(encoding="utf-8")
        found = set(re.findall(r'if path == "(/api/[^"]+)"', source))
        for group in re.findall(r'if path in \(([^)]*)\)', source):
            found.update(re.findall(r'"(/api/[^"]+)"', group))
        found.discard("/api/autorun")  # a GET path
        found.discard("/api/super/file")  # a GET path (1.9.11)
        found.add("/api/act")
        self.assertEqual(sorted(found - boardserve.KNOWN_POST), [])


class RequestTests(ServeCase):
    def setUp(self) -> None:
        super().setUp()
        deadline = time.time() + 10
        while not meter.enabled() and time.time() < deadline:
            time.sleep(0.02)
        self.assertTrue(meter.enabled())

    def test_a_request_is_counted_under_its_name_and_meter_answers_the_snapshot(self) -> None:
        self.assertEqual(self.request("GET", "/nope/never")[0], 404)
        self.assertEqual(self.request("POST", "/api/status")[0], 200)
        self.assertEqual(self.request("POST", "/api/status")[0], 200)
        self.assertEqual(self.request("POST", "/api/not-there")[0], 404)
        status, data, _headers = self.request("POST", "/api/meter")
        self.assertEqual(status, 200)
        result = data["result"]
        self.assertTrue(result["on"])
        rows = {row["name"]: row for row in result["rows"]}
        self.assertEqual(rows["http POST /api/status"]["n"], 2)
        self.assertEqual(rows["http GET other"]["n"], 1)
        self.assertEqual(rows["http POST other"]["n"], 1)
        self.assertNotIn("/nope/never", str(result))
        self.assertEqual(self.request("POST", "/api/meter", header=False)[0], 403)  # the same rule as its neighbours: the header is needed


class BoardBlockTests(unittest.TestCase):
    ROWS = [
        {"name": "http GET /task/*", "n": 9, "wall_ms": 900.0, "cpu_ms": 500.0, "max_ms": 200.0, "min1": {"n": 3, "wall_ms": 600.0, "cpu_ms": 300.0}},
        {"name": "bg.sweep", "n": 4, "wall_ms": 8.0, "cpu_ms": 4.0, "max_ms": 3.0, "min1": {"n": 4, "wall_ms": 8.0, "cpu_ms": 4.0}},
        {"name": "fc.stat", "n": 900, "wall_ms": 0.0, "cpu_ms": 0.0, "max_ms": 0.0, "min1": {"n": 800, "wall_ms": 0.0, "cpu_ms": 0.0}},
    ]

    def test_the_block_has_the_sums_and_the_busiest_rows(self) -> None:
        text = "\n".join(speed.board_lines({"on": True, "rows": self.ROWS}))
        self.assertIn("3 ", text)
        self.assertIn("800", text)
        self.assertIn("304 ms", text)
        self.assertIn("http GET /task/*", text)
        self.assertLess(text.index("http GET /task/*"), text.index("bg.sweep"))

    def test_nothing_without_a_board(self) -> None:
        self.assertEqual(speed.board_lines(None), [])
        self.assertEqual(speed.board_lines({"rows": []}), [])

    def test_board_meter_is_none_when_no_board_runs(self) -> None:
        with mock.patch("core.paths.board_serve_port", return_value=0):
            self.assertIsNone(speed.board_meter(Path(".")))
        with mock.patch("core.paths.board_serve_port", return_value=1):  # nobody listens
            self.assertIsNone(speed.board_meter(Path(".")))


    def test_a_peer_that_answers_garbage_gives_none(self) -> None:
        import socket
        import threading

        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)

            def garbage() -> None:
                connection, _address = listener.accept()
                connection.recv(4096)
                connection.sendall(b"not http at all\r\n\r\n")
                connection.close()

            threading.Thread(target=garbage, daemon=True).start()
            with mock.patch("core.paths.board_serve_port", return_value=listener.getsockname()[1]):
                self.assertIsNone(speed.board_meter(Path(".")))

    def test_a_board_of_another_copy_gives_no_block(self) -> None:
        def fake(path: str) -> dict:
            return {"/api/status": {"root": "/somewhere/else"}, "/api/meter": {"result": {"on": True, "rows": [{"name": "x", "min1": {}}]}}}[path]

        class Answer:
            status = 200

            def __init__(self, data: dict) -> None:
                self.data = data

            def __enter__(self) -> "Answer":
                return self

            def __exit__(self, *_exc: object) -> None:
                return None

            def read(self, *_a: object) -> bytes:
                import json
                return json.dumps(self.data).encode()

        with mock.patch("core.paths.board_serve_port", return_value=1), mock.patch("urllib.request.urlopen", side_effect=lambda request, timeout=0: Answer(fake(request.full_url.split("1/", 1)[1] and "/" + request.full_url.split("/", 3)[3]))):
            self.assertIsNone(speed.board_meter(Path("/this/copy")))
            self.assertIsNotNone(speed.board_meter(Path("/somewhere/else")))


if __name__ == "__main__":
    unittest.main()
