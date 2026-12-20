"""The position index of a task's stream (`streamindex`): the round list and one round come out as the full read gives them, and one round reads only its own bytes."""

from __future__ import annotations

import builtins
import json
import random
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

import support  # noqa: F401 - puts the engine on the path

from modules.task import chatlive, chatrounds, chatstream, promptsource, streamindex

TASK = "tasks/idx"
MAIN = "ahp-chat:/main"
OTHER = "ahp-chat:/other"
SUBCHAT = "ahp-chat:/sub"
BASE = datetime(2026, 10, 2, 10, 0, 0, tzinfo=timezone.utc)


def clock(minutes: float) -> str:
    return (BASE + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def line(record: Dict[str, Any]) -> bytes:
    return (json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8")


def part_text(text: str, number: int = 0) -> Dict[str, Any]:
    return {"kind": "markdown", "id": "m%d" % number, "content": text}


def part_call(name: str) -> Dict[str, Any]:
    return {"kind": "toolCall", "toolCall": {"toolCallId": "c" + name, "toolName": name, "status": "completed", "content": [{"type": "text", "text": "r" * 50}]}}


def turn_lines(rng: random.Random, chat: str, turn: str, minutes: float, parts: int, sub: Any = None, finish: bool = True, size: int = 200) -> List[bytes]:
    """The lines of one turn, in the order they are written: the turn, each part (some written open first, and again final), the end."""
    head: Dict[str, Any] = {"k": "turn", "chat": chat, "turn": turn, "at": clock(minutes), "text": "ask %s %s" % (turn, "word " * rng.randint(1, 60))}
    if sub is not None:
        head["sub"] = sub
    out = [line(head)]
    for number in range(parts):
        body = part_call("tool%d" % (number % 4)) if rng.random() < 0.4 else part_text(("t%d " % number) * rng.randint(0, size) if rng.random() > 0.1 else "   ", number)
        if rng.random() < 0.25:
            out.append(line({"k": "part", "chat": chat, "turn": turn, "i": number, "open": True, "part": dict(body, content="partial") if body["kind"] == "markdown" else body}))
        out.append(line({"k": "part", "chat": chat, "turn": turn, "i": number, "t": [1000 + number, 2000 + number], "part": body}))
    if finish:
        out.append(line({"k": "end", "chat": chat, "turn": turn, "state": "complete", "duration": rng.randint(0, 90000), "usage": {}}))
    return out


def stream_lines(seed: int, turns: int = 30, size: int = 200, junk: bool = True) -> List[bytes]:
    """Turns of a main chat, another chat and a subagent, their lines interleaved (each turn in its own order), with the odd bad line and a `cut`."""
    rng = random.Random(seed)
    queues: List[List[bytes]] = []
    for number in range(turns):
        chat = MAIN if number % 5 else OTHER
        kind = rng.random()
        sub = {"parent": "p", "call": "k"} if kind < 0.1 else ({} if kind < 0.13 else None)
        queues.append(turn_lines(rng, SUBCHAT if sub else chat, "t%d" % number, number * 3, rng.randint(0, 12), sub, finish=rng.random() < 0.9, size=size))
    out: List[bytes] = []
    live = [queue for queue in queues if queue]
    while live:
        queue = rng.choice(live[:3])  # the first few turns are written at once: their lines are interleaved
        out.append(queue.pop(0))
        if not queue:
            live.remove(queue)
        if junk and rng.random() < 0.03:
            out.append(rng.choice([b"not json\n", b"[1, 2]\n", b'{"k": "part", "chat": "c", "turn": "t", "i": -1, "part": {}}\n', b'{"k": "zzz"}\n', b"\n"]))
    if junk:
        out.append(line({"k": "cut", "chat": MAIN, "turn": "t%d" % (turns - 2)}))  # the turns of the main chat after this one are gone
        out += turn_lines(rng, MAIN, "t%d" % (turns - 1), turns * 3 + 1, 3)  # a turn with this id again, after the cut
        out.append(line({"k": "cut", "chat": "ahp-chat:/none", "turn": None}))
    return out


def old_listing(root: Path, task: str) -> List[Dict[str, Any]]:
    """What the list was before the index: the rounds of the whole file."""
    return [{"n": number, "at": item["at"], "head": chatrounds.head_of(item["prompt"]), "tools": len(item["tools"]), "replies": len(item["texts"]),
             "seconds": chatrounds.took(item), "aiu": None, "compact": False,
             "source": promptsource.source_of(item["prompt"])} for number, item in enumerate(chatrounds.of_stream(root, task))]  # from the whole prompt; the list gives it from the head


class CountingOpen:
    """`open` that counts the bytes a binary read hands out, per file name."""

    def __init__(self) -> None:
        self.read: Dict[str, int] = {}
        self.real = builtins.open

    def __call__(self, name: Any, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
        handle = self.real(name, mode, *args, **kwargs)
        if "b" not in mode or "r" not in mode or "+" in mode:
            return handle
        key = Path(str(name)).name
        counter = self

        class Wrapped:
            def __getattr__(self, attribute: str) -> Any:
                return getattr(handle, attribute)

            def __enter__(self) -> "Wrapped":
                handle.__enter__()
                return self

            def __exit__(self, *exc: Any) -> Any:
                return handle.__exit__(*exc)

            def read(self, *more: Any) -> bytes:
                data = handle.read(*more)
                counter.read[key] = counter.read.get(key, 0) + len(data)
                return data

            def readline(self, *more: Any) -> bytes:
                data = handle.readline(*more)
                counter.read[key] = counter.read.get(key, 0) + len(data)
                return data

        return Wrapped()


class IndexCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.stream = chatstream.stream_file(self.root, TASK)
        self.stream.parent.mkdir(parents=True)
        self.idx = streamindex.index_file(self.root, TASK)
        streamindex.forget()
        self.addCleanup(streamindex.forget)

    def put(self, lines: List[bytes], tail: bytes = b"") -> None:
        self.stream.write_bytes(b"".join(lines) + tail)

    def add(self, lines: List[bytes], tail: bytes = b"") -> None:
        with open(str(self.stream), "ab") as handle:
            handle.write(b"".join(lines) + tail)

    def same(self, note: str = "") -> int:
        """The list, each round whole and the turn of each round, from the index and from the full read: equal. Returns the number of rounds."""
        was = old_listing(self.root, TASK)
        self.assertEqual(chatrounds.listing(self.root, TASK), was, note)
        rounds = chatrounds.of_stream(self.root, TASK)
        for number, item in enumerate(rounds):
            expected = dict(chatrounds._whole(number, item), source=promptsource.source_of(item["prompt"]))  # `one` says who said it (`_faces`)
            self.assertEqual(chatrounds.one(self.root, TASK, number), expected, "%s round %d" % (note, number))
            found = {"at": item["at"], "prompt": item["prompt"]}
            full = chatstream.turn_of_round(chatstream.read(self.root, TASK)["turns"], found["at"], found["prompt"])
            self.assertEqual(chatrounds._turn_of(self.root, TASK, found), full, "%s turn %d" % (note, number))
            self.assertEqual(chatrounds.stream_items(self.root, TASK, found), chatlive.items_of(full, False, {}, self.root) if full is not None else None, "%s items %d" % (note, number))
        for number in (len(rounds), len(rounds) + 5, -1, True, None, "0"):
            self.assertIsNone(chatrounds.one(self.root, TASK, number), "%s %r" % (note, number))
        for at, prompt in (("2026-10-02T09:00:00.000Z", "nothing"), ("garbage", "x"), (None, None), (clock(3.01), "ask t1 word")):
            self.assertEqual(chatrounds._turn_of(self.root, TASK, {"at": at, "prompt": prompt}),
                             chatstream.turn_of_round(chatstream.read(self.root, TASK)["turns"], at, prompt), note)
        return len(rounds)


class SameAsFullReadTests(IndexCase):
    def test_generated_streams_give_the_same_list_rounds_and_turns(self) -> None:
        for seed in range(8):
            with self.subTest(seed=seed):
                if self.idx.exists():
                    self.idx.unlink()
                streamindex.forget()
                self.put(stream_lines(seed, turns=12 + seed * 4))
                self.assertGreater(self.same("seed %d" % seed), 3)
                self.assertTrue(self.idx.exists())

    def test_the_index_is_used_for_a_stream_that_has_one_and_the_list_does_not_read_the_whole_file(self) -> None:
        self.put(stream_lines(1, turns=20))
        self.assertEqual(chatrounds.listing(self.root, TASK), old_listing(self.root, TASK))
        was = old_listing(self.root, TASK)
        with mock.patch.object(chatstream, "read", side_effect=AssertionError("the whole file was read")):
            self.assertEqual(chatrounds.listing(self.root, TASK), was)
            self.assertIsNotNone(chatrounds.one(self.root, TASK, 0))

    def test_a_stream_that_grows_is_indexed_from_its_old_end_and_gives_the_same_each_time(self) -> None:
        lines = stream_lines(2, turns=30, junk=False)
        cut = len(lines) // 3
        self.put(lines[:cut])
        self.same("first")
        first = streamindex.load(self.root, TASK, chatrounds._label(), chatrounds._summary)
        for step in range(cut, len(lines), 7):
            self.add(lines[step:step + 7])
            self.same("step %d" % step)
        self.assertGreater(streamindex.load(self.root, TASK, chatrounds._label(), chatrounds._summary).size, first.size)
        streamindex.forget()  # from the file on disk now
        self.same("from disk")

    def test_only_the_new_tail_of_a_grown_stream_is_read(self) -> None:
        self.put(stream_lines(3, turns=40, size=400, junk=False))
        chatrounds.listing(self.root, TASK)
        self.add(turn_lines(random.Random(1), MAIN, "tnew", 500, 3))
        counter = CountingOpen()
        with mock.patch.object(builtins, "open", counter):
            chatrounds.listing(self.root, TASK)
        self.assertLess(counter.read.get(self.stream.name, 0), 20000)
        self.same("grown")

    def test_a_line_being_written_is_read_as_the_full_read_reads_it_and_is_indexed_once_it_is_whole(self) -> None:
        lines = stream_lines(4, turns=10, junk=False)
        self.put(lines)
        self.same("whole")
        whole = line({"k": "turn", "chat": MAIN, "turn": "tcut", "at": clock(900), "text": "late ask"})
        self.add([], tail=whole[:-1])  # a complete record with no newline yet: the full read takes it
        self.assertEqual(chatrounds.listing(self.root, TASK)[-1]["head"], "late ask")
        self.same("no newline")
        self.add([], tail=b"\n")
        self.same("newline came")
        self.add([], tail=line({"k": "part", "chat": MAIN, "turn": "tcut", "i": 0, "part": part_text("x")})[:25])  # cut in the middle of a record
        self.same("cut record")
        self.add([], tail=b'" more"}}\n')  # the rest joins the cut piece: one bad line
        self.same("joined")

    def test_an_empty_or_missing_stream_and_a_stream_of_bad_lines(self) -> None:
        self.assertEqual(chatrounds.listing(self.root, TASK), [])
        self.assertIsNone(chatrounds.one(self.root, TASK, 0))
        self.put([])
        self.same("empty")
        self.assertEqual(chatrounds.listing(self.root, TASK), [])
        self.put([b"junk\n", b"\xff\xfe\n", b"{}\n"])
        self.same("junk")
        self.assertFalse(self.idx.exists() and json.loads(self.idx.read_text(encoding="utf-8"))["turns"])
        self.stream.unlink()
        self.same("gone")

    def test_a_line_longer_than_the_bound_is_left_out_as_the_reader_leaves_it(self) -> None:
        lines = stream_lines(5, turns=8, junk=False)
        self.put(lines[:6] + [b'{"k": "part", "chat": "c", "turn": "x", "i": 0, "part": {"kind": "markdown", "content": "' + b"y" * (chatstream.LINE_MAX + 100) + b'"}}\n'] + lines[6:])
        self.same("long line")


class StaleIndexTests(IndexCase):
    def test_no_index_file_corrupt_index_and_a_missing_one_are_built_again(self) -> None:
        self.put(stream_lines(6, turns=15))
        self.same("built")
        for damage in (b"", b"{", b"[]", b'{"v": 1}', b'{"v": 99, "turns": []}', b"\xff\xfe"):
            self.idx.write_bytes(damage)
            streamindex.forget()
            self.same("damage %r" % damage)
            self.assertEqual(json.loads(self.idx.read_text(encoding="utf-8"))["v"], streamindex.VERSION)
        self.idx.unlink()
        streamindex.forget()
        self.same("deleted")

    def test_an_index_that_says_things_the_file_does_not_hold_is_not_trusted(self) -> None:
        self.put(stream_lines(7, turns=15))
        self.same("built")
        data = json.loads(self.idx.read_text(encoding="utf-8"))
        data["turns"][0]["r"] = [[3, 20]]  # a range that is not a line of this turn
        data["turns"][1]["r"] = [[0, 10 ** 9]]  # a range beyond the file
        self.idx.write_text(json.dumps(data), encoding="utf-8")
        streamindex.forget()
        self.same("wrong ranges")  # the file is read in full where a range does not fit; the answer is the full read's

    def test_a_stream_that_shrank_or_was_changed_before_the_indexed_end_is_indexed_again(self) -> None:
        lines = stream_lines(8, turns=20, junk=False)
        self.put(lines)
        self.same("whole")
        self.put(lines[:len(lines) // 2])  # shorter
        self.same("shorter")
        self.put(lines[:len(lines) // 2] + stream_lines(9, turns=20, junk=False))  # the same start, then something else
        self.same("longer")
        other = stream_lines(10, turns=20, junk=False)
        self.put(other)  # larger, with another start
        self.same("replaced")
        again = b"".join(other)
        self.stream.write_bytes(again[:5] + b"Z" + again[6:])  # the same size, the start changed
        self.same("start changed")
        self.stream.write_bytes(again[:-9] + b"Z" * 8 + b"\n")  # the same size, the end changed
        self.same("end changed")

    def test_the_summary_of_another_make_is_not_used(self) -> None:
        self.put(stream_lines(11, turns=10))
        self.same("a")
        with mock.patch.object(chatrounds, "HEAD_CHARS", 20):
            self.assertEqual(chatrounds.listing(self.root, TASK), old_listing(self.root, TASK))
            self.assertLessEqual(max(len(item["head"]) for item in chatrounds.listing(self.root, TASK)), 20)

    def test_an_index_that_cannot_be_written_is_no_failure(self) -> None:
        self.put(stream_lines(12, turns=10))
        with mock.patch.object(Path, "write_text", side_effect=OSError("read only")):
            self.same("no write")
        self.assertFalse(self.idx.exists())

    def test_a_cut_that_arrives_after_the_turns_were_indexed_takes_them_away(self) -> None:
        rng = random.Random(3)
        lines = turn_lines(rng, MAIN, "a", 1, 2) + turn_lines(rng, MAIN, "b", 2, 2) + turn_lines(rng, MAIN, "c", 3, 2)
        self.put(lines)
        self.assertEqual(self.same("three"), 3)
        self.add([line({"k": "cut", "chat": MAIN, "turn": "a"})])
        self.assertEqual(self.same("cut"), 1)
        self.add(turn_lines(rng, MAIN, "b", 4, 1))  # a turn with the id of a cut one starts again, empty of what was before
        self.assertEqual(self.same("again"), 2)
        self.add([line({"k": "cut", "chat": MAIN, "turn": None})])
        self.assertEqual(self.same("all"), 0)


class BytesReadTests(IndexCase):
    def big(self, turns: int, size: int) -> None:
        self.put(stream_lines(21, turns=turns, size=size, junk=False))

    def test_an_old_round_reads_about_its_own_size_and_the_list_reads_no_line_of_the_stream(self) -> None:
        self.big(400, 1500)
        total = self.stream.stat().st_size
        self.assertGreater(total, 3 * 1024 * 1024)
        chatrounds.listing(self.root, TASK)  # builds and writes the index
        streamindex.forget()  # a new process: the index comes from the file
        found = chatrounds.listing(self.root, TASK)
        old = found[3]
        turn_bytes = sum(length for entry in streamindex.load(self.root, TASK, chatrounds._label(), chatrounds._summary).entries if entry["at"] == old["at"] for _, length in entry["r"])
        counter = CountingOpen()
        with mock.patch.object(builtins, "open", counter):
            streamindex.forget()
            chatrounds.listing(self.root, TASK)
            listed = dict(counter.read)
            counter.read.clear()
            whole = chatrounds.one(self.root, TASK, old["n"])
            shown = chatrounds.stream_round(self.root, TASK, whole)
        self.assertIsNotNone(shown)
        self.assertEqual(listed.get(self.stream.name, 0), 2 * 4096 if total > 2 * 4096 else total)  # the two ends that tell the index fits
        read = counter.read.get(self.stream.name, 0)
        self.assertLess(read, turn_bytes * 4 + 3 * 4096 * 2, (read, turn_bytes))
        self.assertLess(read * 50, total)
        # the same round the old way: the whole file
        counter.read.clear()
        with mock.patch.object(builtins, "open", counter):
            chatstream.read(self.root, TASK)
        self.assertGreaterEqual(counter.read.get(self.stream.name, 0), total - 1)


if __name__ == "__main__":
    unittest.main()
