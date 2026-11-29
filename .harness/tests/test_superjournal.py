"""The journal of the super agent (`modules/task/superjournal.py`): one line per event, the limits, redaction, a bad line, the merge of old days."""

from __future__ import annotations

import json
import threading
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest import mock

import support  # noqa: F401 - puts the engine on the path
from support import HarnessTestCase

from modules.task import superhome, superjournal

HOME = ".workspace/super"
MOMENT = datetime(2026, 11, 29, 14, 2, 9, tzinfo=timezone.utc)


class JournalCase(HarnessTestCase):
    def day_file(self, day: str = "") -> Path:
        return self.root / HOME / "journal" / f"{day or superhome.local_day(MOMENT)}.jsonl"

    def put(self, kind: str = "turn", **fields) -> bool:
        return superjournal.append(self.root, kind, moment=MOMENT, **fields)

    def raw_lines(self, day: str = "") -> list:
        return self.day_file(day).read_bytes().split(b"\n")[:-1]


class AppendTests(JournalCase):
    def test_the_first_line_makes_the_journal_folder_and_nothing_else_of_it(self) -> None:
        self.assertFalse((self.root / HOME).exists())
        self.assertTrue(self.put("turn", turn="t41", layer="super", cost=0.4, what="ask"))
        found = json.loads(self.raw_lines()[0])
        self.assertEqual(found, {"at": "2026-11-29T14:02:09Z", "kind": "turn", "turn": "t41", "layer": "super", "cost": 0.4, "what": "ask"})
        self.assertEqual(sorted(p.name for p in (self.root / HOME / "journal").iterdir()), [self.day_file().name])

    def test_lines_are_added_in_order_and_read_back_in_one_pass(self) -> None:
        for number in range(5):
            self.put("did", state="start", cid=f"super:t1:{number}")
        read = superjournal.read(self.root, superhome.local_day(MOMENT))
        self.assertEqual((read["bad"], read["problem"], [line["cid"] for line in read["lines"]]), (0, "", [f"super:t1:{n}" for n in range(5)]))

    def test_a_kind_it_does_not_know_and_the_over_line_are_not_written(self) -> None:
        self.assertFalse(self.put("chatter"))
        self.assertFalse(self.put("over", n=3))
        self.assertFalse((self.root / HOME).exists())

    def test_threads_appending_at_once_leave_whole_lines(self) -> None:
        def work(number: int) -> None:
            for step in range(25):
                self.put("note", task=f"t{number}", why="stopped", said="é" * 40, step=step)

        threads = [threading.Thread(target=work, args=(n,)) for n in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        read = superjournal.read(self.root, superhome.local_day(MOMENT))
        self.assertEqual((len(read["lines"]), read["bad"]), (150, 0))

    def test_secrets_are_taken_out_before_the_line_is_written_the_persons_words_too(self) -> None:
        self.put("home", said="my password=hunter22xyz and token=abcDEF123456", note="see /Users/someone/work/x")
        text = self.day_file().read_text(encoding="utf-8")
        self.assertNotIn("hunter22xyz", text)
        self.assertNotIn("abcDEF123456", text)
        self.assertNotIn("/Users/someone", text)

    def test_the_words_of_a_person_are_cut_to_300_characters(self) -> None:
        self.put("home", said="字" * 1000, id="H1")
        found = json.loads(self.raw_lines()[0])
        self.assertEqual(len(found["said"]), superjournal.QUOTE_CHARS)
        self.assertTrue(found["said"].endswith("…"))

    def test_a_line_is_at_most_2_kb_and_keeps_its_time_and_kind(self) -> None:
        self.put("note", task="t", why="x" * 5000, said="y" * 5000, other="z" * 5000, n=1)
        line = self.raw_lines()[0]
        self.assertLessEqual(len(line), superjournal.LINE_BYTES)
        found = json.loads(line)
        self.assertEqual((found["at"], found["kind"], found["task"]), ("2026-11-29T14:02:09Z", "note", "t"))

    def test_a_did_line_carries_the_sent_text_up_to_12_kb_and_only_a_did_line(self) -> None:
        self.put("did", state="start", task="t", act="send", text="目" * 9000, cid="c1")  # 27000 bytes
        self.put("note", task="t", text="n" * 6000)
        first, second = self.raw_lines()
        did = json.loads(first)
        self.assertLessEqual(len(did["text"].encode("utf-8")), superjournal.TEXT_BYTES)
        self.assertGreater(len(did["text"]), 3000)
        self.assertEqual((did["task"], did["cid"]), ("t", "c1"))
        self.assertLessEqual(len(second), superjournal.LINE_BYTES)

    def test_after_5_mb_in_a_day_the_text_stops_and_one_over_line_counts_what_was_left_out(self) -> None:
        self.put("turn", turn="t1")
        with mock.patch.object(superjournal, "DAY_BYTES", self.day_file().stat().st_size + 1):
            wrote = [self.put("note", task="t", said="x" * 100) for _ in range(5)]
            self.assertEqual(wrote, [True, False, False, False, False])
            self.assertFalse(self.put("turn", turn="t9"))
            self.assertFalse(self.put("turn", turn="t10"))
        lines = [json.loads(line) for line in self.raw_lines()]
        self.assertEqual([line["kind"] for line in lines], ["turn", "note", "over"])
        self.assertEqual(lines[-1]["n"], 6)  # four notes and two turns were left out; one over line, counted up

    def test_no_line_is_lost_by_the_over_line_before_the_limit(self) -> None:
        with mock.patch.object(superjournal, "DAY_BYTES", 10**9):
            for number in range(10):
                self.put("turn", turn=f"t{number}")
        self.assertEqual(len(self.raw_lines()), 10)


class BadLineTests(JournalCase):
    def test_a_bad_line_does_not_hide_the_others(self) -> None:
        self.put("turn", turn="t1")
        with open(str(self.day_file()), "ab") as handle:
            handle.write(b"{not json\n[1, 2]\n{\"no\": \"kind\"}\n\xff\xfe\n\n")
        self.put("turn", turn="t2")
        read = superjournal.read(self.root, superhome.local_day(MOMENT))
        self.assertEqual([line["turn"] for line in read["lines"]], ["t1", "t2"])
        self.assertEqual(read["bad"], 4 + 1)  # the empty line is a bad line too

    def test_a_cut_line_does_not_spoil_the_next_one(self) -> None:
        self.put("turn", turn="t1")
        with open(str(self.day_file()), "ab") as handle:
            handle.write(b'{"at": "2026-11-29T14:02:09Z", "kind": "tu')  # a write that stopped half way
        self.put("turn", turn="t2")
        read = superjournal.read(self.root, superhome.local_day(MOMENT))
        self.assertEqual(([line["turn"] for line in read["lines"]], read["bad"]), (["t1", "t2"], 1))

    def test_a_missing_day_and_a_bad_key_are_a_problem_not_an_error(self) -> None:
        self.assertEqual(superjournal.read(self.root, "2026-01-01")["problem"], "missing")
        self.assertEqual(superjournal.read(self.root, "../../x")["problem"], "outside")

    def test_a_newer_home_is_not_read_or_written(self) -> None:
        self.put("turn", turn="t1")
        (self.root / HOME / "home.json").write_text(json.dumps({"format": 9}), encoding="utf-8")
        self.assertFalse(self.put("turn", turn="t2"))
        self.assertEqual(superjournal.read(self.root, superhome.local_day(MOMENT))["problem"], "newer")
        self.assertEqual(len(self.raw_lines()), 1)


class MergeTests(JournalCase):
    def day(self, text: str, said: str = "x") -> None:
        moment = datetime.fromisoformat(f"{text}T12:00:00+00:00")
        with mock.patch.object(superhome, "local_day", return_value=text):
            superjournal.append(self.root, "note", moment=moment, task="t", said=said)

    def test_days_older_than_30_are_merged_into_their_month_and_removed(self) -> None:
        for text in ("2026-10-02", "2026-10-03", "2026-10-30", "2026-11-20", "2026-11-28"):
            self.day(text, said=text)
        merged = superjournal.merge_old(self.root, today=date(2026, 11, 29))
        self.assertEqual(merged, 2)  # 10-30 is 30 days old, not older
        left = superjournal.days(self.root)
        self.assertEqual(left, ["2026-10-30", "2026-11-20", "2026-11-28"])
        month = superjournal.read(self.root, "2026-10")
        self.assertEqual([line["said"] for line in month["lines"]], ["2026-10-02", "2026-10-03"])

    def test_a_merge_that_ran_twice_or_stopped_half_way_does_not_double_a_day(self) -> None:
        self.day("2026-09-01", said="a")
        self.day("2026-09-02", said="b")
        source = self.day_file("2026-09-01")
        saved = source.read_bytes()
        superjournal.merge_old(self.root, today=date(2026, 11, 29))
        source.write_bytes(saved)  # the removal did not happen
        self.assertEqual(superjournal.merge_old(self.root, today=date(2026, 11, 29)), 1)
        self.assertEqual([line["said"] for line in superjournal.read(self.root, "2026-09")["lines"]], ["a", "b"])

    def test_nothing_to_merge_makes_nothing(self) -> None:
        self.assertEqual(superjournal.merge_old(self.root, today=date(2026, 11, 29)), 0)
        self.assertFalse((self.root / HOME).exists())


if __name__ == "__main__":
    unittest.main()
