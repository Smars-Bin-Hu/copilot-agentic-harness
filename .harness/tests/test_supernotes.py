"""The notes of the super agent (`modules/task/supernotes.py`): which waits are noted, once, and how; handled; the topic; a journal that cannot be written; how often the journal is read."""

from __future__ import annotations

import copy
import json
import queue
import threading
import unittest
from datetime import datetime, timezone
from typing import Any, Dict, List
from unittest import mock

import support  # noqa: F401 - puts the engine on the path
from support import HarnessTestCase

from modules.task import superhome, superjournal, supernotes

DAY = "2026-11-29"


def item(task: str = "orders-nightly-load", why: str = "plan", since: str = "2026-11-29T10:00:00Z", **more: Any) -> Dict[str, Any]:
    return dict({"id": f"{task}|{why}|{since}", "task": task, "why": why, "since": since, "title": "Plan to approve", "detail": ""}, **more)


def view(*items: Dict[str, Any], mates: Any = None) -> Dict[str, Any]:
    names = sorted({one["task"] for one in items}) if mates is None else mates
    return {"items": list(items), "mates": [{"task": name, "state": "you"} for name in names]}


class NotesCase(HarnessTestCase):
    def setUp(self) -> None:
        super().setUp()
        patch = mock.patch.object(superhome, "local_day", lambda moment=None: DAY)  # the journal's day is the notes' day: on any other date the tests wrote one file and read another (failed on 2026-11-30)
        patch.start()
        self.addCleanup(patch.stop)

    def make(self, threaded: bool = False) -> supernotes.Notes:
        return supernotes.Notes(self.root, threaded=threaded, local_day=lambda: DAY)

    def journal(self) -> List[Dict[str, Any]]:
        return superjournal.read(self.root, DAY)["lines"]

    def notes_in_journal(self) -> List[Dict[str, Any]]:
        return [line for line in self.journal() if line["kind"] == "note"]


class KindTests(NotesCase):
    def test_each_kind_gives_one_note_with_the_task_the_kind_and_the_words(self) -> None:
        notes = self.make()
        asked = item("a-task", "asking", question={"message": "Which table should it load?", "options": []}, title="Question")
        sent = superjournal.append(self.root, "did", state="done", by="super", task="d-task", act="send", cid="super:t1:0")
        self.assertTrue(sent)
        first = view(item("p-task", "plan", title="Plan waits for you"), item("e-task", "error", title="The turn ended in an error", detail="exit 2"),
                     item("s-task", "stuck", title="No news for 20 minutes"), item("c-task", "accept", title="Delivered", said="All done."), asked,
                     mates=["p-task", "e-task", "s-task", "c-task", "a-task", "d-task"])
        first["mates"][-1]["state"] = "work"
        self.assertEqual(len(notes.update(first)), 5)  # `d-task` works: a task that works has no item, so no note
        second = view(item("p-task", "plan"), item("e-task", "error"), item("s-task", "stuck"), item("c-task", "accept"), asked, mates=["p-task", "e-task", "s-task", "c-task", "a-task", "d-task"])
        second["mates"][-1]["state"] = "idle"
        self.assertEqual(len(notes.update(second)), 1)  # the task sent to has worked and stopped: it answered
        topic = notes.topic(second)
        self.assertEqual({note["kind"] for note in topic["items"]}, set(supernotes.KINDS))
        self.assertEqual(len(topic["items"]), 6)  # a plan and a question are both `wait`
        by_task = {note["task"]: note for note in topic["items"]}
        self.assertEqual(by_task["a-task"]["said"].splitlines()[0], "Which table should it load?")
        self.assertIn("exit 2", by_task["e-task"]["said"])
        self.assertEqual(by_task["c-task"]["said"].splitlines()[0], "All done.")
        notes.flush()
        saved = self.notes_in_journal()
        self.assertEqual(sorted(line["task"] for line in saved), sorted(by_task))
        self.assertEqual({line["why"] for line in saved}, {"plan", "error", "stuck", "accept", "asking", "answered"})
        for line in saved:
            self.assertEqual(sorted(line), sorted(["at", "kind", "id", "task", "why", "since", "said"]))

    def test_a_turn_the_person_cancelled_is_not_noted(self) -> None:
        notes = self.make()
        self.assertEqual(notes.update(view(item("b", "cancelled"))), [])
        self.assertEqual(notes.topic(view())["items"], [])
        self.assertEqual(self.notes_in_journal(), [])

    def test_the_end_of_a_turn_that_waits_for_a_reply_and_the_other_waits_of_the_queue_are_waits(self) -> None:
        notes = self.make()
        shown = view(item(why="stopped", said="Done. Which table next?"), item("c", "commit"), item("d", "something-new"))
        self.assertEqual(len(notes.update(shown)), 3)
        self.assertEqual({one["kind"] for one in notes.topic(shown)["items"]}, {"wait"})
        self.assertEqual({one["why"] for one in self.notes_in_journal()}, {"stopped", "commit", "something-new"})

    def test_an_answer_is_handled_when_its_task_waits_for_nothing_any_more(self) -> None:
        superjournal.append(self.root, "did", state="done", task="x-task", act="send", moment=None)
        notes = self.make()
        stopped = view(item("x-task", "stopped", since=supernotes.stamp(datetime.now(timezone.utc)), said="Columns renamed."), mates=["x-task"])  # H2: the reply's wait began after the send and around the time it is noted (a wait far later is another one)
        self.assertEqual(len(notes.update(stopped)), 1)  # one note: the answer, not a second one for the stopped wait
        self.assertFalse(notes.topic(stopped)["items"][0]["handled"])
        quiet = view(mates=["x-task"])
        notes.update(quiet)
        self.assertTrue(notes.topic(quiet)["items"][0]["handled"])

    def test_an_answer_is_handled_when_its_task_waits_for_something_else(self) -> None:  # 1.10: it said "handled" on the page and Clean up could not take it
        superjournal.append(self.root, "did", state="done", task="x-task", act="send", moment=None)
        notes = self.make()
        stopped = view(item("x-task", "stopped", since="2999-01-01T00:00:00Z", said="Columns renamed."), mates=["x-task"])
        notes.update(stopped)
        moved = view(item("x-task", "req", since="2999-01-01T00:05:00Z"), mates=["x-task"])
        notes.update(moved)
        topic = {one["kind"]: one["handled"] for one in notes.topic(moved)["items"]}
        self.assertEqual(topic, {"answered": True, "wait": False})
        self.assertEqual(notes.clean(moved), 1)
        self.assertEqual([one["kind"] for one in notes.topic(moved)["items"]], ["wait"])

    def test_the_same_item_in_ten_works_is_one_note_and_so_after_a_restart(self) -> None:
        notes = self.make()
        same = view(item())
        counts = [len(notes.update(copy.deepcopy(same))) for _ in range(10)]
        self.assertEqual(counts, [1] + [0] * 9)
        self.assertEqual(len(self.notes_in_journal()), 1)
        again = self.make()  # a restart of the board
        self.assertEqual(again.update(copy.deepcopy(same)), [])
        self.assertEqual(len(self.notes_in_journal()), 1)
        self.assertEqual([note["task"] for note in again.topic(same)["items"]], ["orders-nightly-load"])

    def test_an_item_that_goes_is_handled_and_one_that_comes_back_with_a_new_start_is_new(self) -> None:
        notes = self.make()
        notes.update(view(item()))
        self.assertFalse(notes.topic(view(item()))["items"][0]["handled"])
        gone = view(mates=["orders-nightly-load"])
        notes.update(gone)
        self.assertTrue(notes.topic(gone)["items"][0]["handled"])
        self.assertEqual(len(self.notes_in_journal()), 1)  # nothing is written for it
        back = view(item(since="2026-11-29T11:30:00Z"))
        self.assertEqual(len(notes.update(back)), 1)
        topic = notes.topic(back)["items"]
        self.assertEqual([note["handled"] for note in topic], [True, False])

    def test_clean_takes_the_handled_notes_out_of_the_topic_and_keeps_them_in_the_journal(self) -> None:  # 1.9.27
        notes = self.make()
        notes.update(view(item()))
        self.assertEqual(notes.clean(view(item())), 0)  # nothing is handled: nothing goes
        back = view(item(since="2026-11-29T11:30:00Z"))
        notes.update(back)
        before = notes.version
        self.assertEqual(notes.clean(back), 1)  # the old wait is handled, the new one is open
        self.assertGreater(notes.version, before)  # the topic is worked out again
        self.assertEqual([note["handled"] for note in notes.topic(back)["items"]], [False])
        self.assertEqual(len(self.notes_in_journal()), 2)  # the notes stay (Today reads them)
        cleans = [line for line in self.journal() if line.get("kind") == "clean"]
        self.assertEqual([len(line["ids"].split()) for line in cleans], [1])
        self.assertEqual(notes.clean(back), 0)  # once
        again = self.make()  # a restart reads the clean line
        again.update(back)
        self.assertEqual([note["handled"] for note in again.topic(back)["items"]], [False])
        first = view(item())  # the cleaned wait comes back with the same start: shown again, open
        self.assertEqual([note["handled"] for note in again.topic(first)["items"]], [False, True])

    def test_an_item_without_a_start_time_is_one_note_while_it_stays_and_a_new_one_after_it_went(self) -> None:
        notes = self.make()
        bare = view(item(since=""))
        self.assertEqual((len(notes.update(bare)), len(notes.update(bare))), (1, 0))
        notes.update(view(mates=["orders-nightly-load"]))
        with mock.patch.object(supernotes.superhome, "now", lambda: datetime(2026, 11, 29, 15, 0, 0, tzinfo=timezone.utc)):  # a later moment: the id of a note with no start time holds its own time
            self.assertEqual(len(notes.update(bare)), 1)
        self.assertEqual(len(notes.topic(bare)["items"]), 2)

    def test_a_note_is_handled_only_when_its_wait_is_not_among_the_items_even_after_a_restart(self) -> None:
        notes = self.make()
        notes.update(view(item()))
        again = self.make()
        again.update(view(mates=["orders-nightly-load"]))
        self.assertTrue(again.topic(view(mates=["orders-nightly-load"]))["items"][0]["handled"])

    def test_the_topic_holds_the_newest_notes_oldest_first_and_counts_the_rest(self) -> None:
        notes = self.make()
        total = supernotes.MAX_NOTES + 7
        for number in range(total):
            notes.update(view(item(f"task-{number:03d}")))
        topic = notes.topic(view())
        self.assertEqual((len(topic["items"]), topic["more"]), (supernotes.MAX_NOTES, 7))
        self.assertEqual([note["task"] for note in topic["items"]][:2], ["task-007", "task-008"])
        self.assertEqual(topic["items"][-1]["task"], f"task-{total - 1:03d}")

    def test_the_answer_is_noted_when_a_stopped_wait_began_after_the_send_even_if_no_work_was_seen(self) -> None:
        superjournal.append(self.root, "did", state="done", task="x-task", act="send", moment=None)
        notes = self.make()
        quiet = view(mates=["x-task"])
        quiet["mates"][0]["state"] = "idle"
        self.assertEqual(notes.update(quiet), [])  # never seen to work, no stopped wait: nothing to say
        stopped = view(item("x-task", "stopped", since="2999-01-01T00:00:00Z", said="Columns renamed."), mates=["x-task"])
        stopped["mates"][0]["state"] = "you"
        self.assertEqual(len(notes.update(stopped)), 1)
        self.assertEqual(notes.update(stopped), [])
        self.assertEqual(notes.topic(stopped)["items"][0]["said"].splitlines()[0], "Columns renamed.")
        self.assertEqual(notes.topic(stopped)["items"][0]["kind"], "answered")

    def test_a_note_never_holds_a_path_a_machine_name_or_a_chat_id(self) -> None:
        notes = self.make()
        host = supernotes.host_names()
        words = "Wrote /Users/someone/work/repo/out.csv and C:\\data\\run\\x.log for c-0123456789abcdef chat 123e4567-e89b-12d3-a456-426614174000" + (f" on {host[0]}" if host else "")
        notes.update(view(item(title=words, detail="see /var/tmp/a/b.txt")))
        notes.flush()
        blobs = [json.dumps(self.notes_in_journal()[0]), json.dumps(notes.topic(view())["items"][0])]
        for blob in blobs:
            for bad in ("/Users", "someone", "C:", "/var", "c-0123456789abcdef", "123e4567"):
                self.assertNotIn(bad, blob)
            if host:
                self.assertNotIn(host[0], blob)
            self.assertIn("out.csv", blob)


class JournalReadTests(NotesCase):
    def test_the_journal_is_not_read_again_when_it_did_not_change(self) -> None:
        notes = self.make()
        with mock.patch.object(supernotes.superjournal, "read", wraps=superjournal.read) as read:
            for _ in range(6):
                notes.update(view())
            self.assertEqual(read.call_count, 1)  # the first work reads; a missing file stays missing
            superjournal.append(self.root, "did", task="x-task", act="send", state="done")
            notes.update(view())
            notes.update(view())
            self.assertEqual(read.call_count, 2)  # it grew: read once more, then not again
            self.assertEqual(notes.reads, 2)

    def test_a_new_day_reads_the_new_file(self) -> None:
        day = {"v": DAY}
        notes = supernotes.Notes(self.root, threaded=False, local_day=lambda: day["v"])
        notes.update(view(item()))
        day["v"] = "2026-11-30"
        notes.update(view(item()))
        self.assertEqual(notes.reads, 2)
        self.assertEqual(len(notes.update(view(item()))), 0)  # a wait that spans midnight is not noted again


class WriterTests(NotesCase):
    def test_a_journal_that_cannot_be_written_keeps_the_note_in_memory_and_says_so(self) -> None:
        notes = self.make()
        with mock.patch.object(supernotes.superjournal, "append", return_value=False):
            self.assertEqual(len(notes.update(view(item()))), 1)
        topic = notes.topic(view(item()))
        self.assertEqual((len(topic["items"]), topic["memory_only"]), (1, True))
        with mock.patch.object(supernotes.superjournal, "append", side_effect=OSError("disk")):
            self.assertEqual(len(notes.update(view(item("other-task")))), 1)  # no exception reaches the caller
        self.assertEqual(len(notes.topic(view())["items"]), 2)

    def test_the_hub_does_not_wait_for_a_slow_disk(self) -> None:
        notes = self.make(threaded=True)
        gate, entered = threading.Event(), threading.Event()
        real = superjournal.append

        def slow(*args: Any, **kwargs: Any) -> bool:
            entered.set()
            gate.wait(10)
            return real(*args, **kwargs)

        with mock.patch.object(supernotes.superjournal, "append", slow):
            self.assertEqual(len(notes.update(view(item()))), 1)  # returns while the append is still stuck
            self.assertTrue(entered.wait(5))
            self.assertFalse(gate.is_set())
            self.assertEqual(len(notes.topic(view(item()))["items"]), 1)  # the note is in the topic already
            gate.set()
            self.assertTrue(notes.flush())
        self.assertEqual(len(self.notes_in_journal()), 1)

    def test_a_full_queue_is_memory_only_not_an_error(self) -> None:
        notes = self.make(threaded=True)
        notes._queue = queue.Queue(1)
        notes._queue.put_nowait(("x", {}))
        with mock.patch.object(notes, "_thread", mock.Mock(is_alive=lambda: True)):
            notes.update(view(item()))
        self.assertTrue(notes.topic(view(item()))["memory_only"])


if __name__ == "__main__":
    unittest.main()
