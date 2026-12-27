"""The screens of what a source says about objects: the blocks of the Automation page (`eventpage.watch_blocks`), the text of a row, the local time, the line that says why the super agent woke and
the follow-ups tray (`superfollow`). Every name, note and author comes from outside: each test of words uses hostile ones, which stay text and are cut."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List
from unittest import mock

from test_eventbox import BoxCase

from core import sources
from core.messages import text as say
from modules.task import eventpage, superfollow

HOSTILE = "<img src=x onerror=alert(1)> {n} {note} %s"
LONG = "x" * 5000
SOURCE = "ado/news"
SPEC = {"label": "Azure DevOps", "follow": {"of": {"item": "a", "pr": "a", "run": "a"}, "names": {"item": "Ticket", "pr": "PR", "run": "Run"}},
        "kinds": {"assigned": {"label": "Work item", "says": "assigned to you", "icon": "ticket"}, "comment": {"label": "Work item", "says": "new comment", "many": "{n} comments", "icon": "reply"},
                  "run": {"label": "Pipeline", "says": "failed", "shows": "failed on {note}", "many": "failed {n} times", "icon": "ban"}}}


def utc(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def today(hour: int, minute: int) -> datetime:
    return datetime.now().replace(hour=hour, minute=minute, second=0, microsecond=0)


def event(**more: Any) -> Dict[str, Any]:
    """A row of the inbox as its page view has it."""
    return dict({"id": "e-1", "source": SOURCE, "state": "notify", "out": "events.out.notify", "job": "300118", "what": "comment", "what_label": "Work item", "label": "Azure DevOps", "says": "new comment", "many": "{n} comments",
                 "shows": "", "note": "", "author": "Ana Dev", "icon": "reply", "connection": "work", "env": "none", "at": utc(today(13, 5)), "seen_at": 0, "more": 0, "task": "", "choice": "notify", "playbook": "",
                 "reason": "", "why": "", "error": "", "acts": ["start", "dismiss"], "need": True, "day": datetime.now().date().isoformat()}, **more)


class RowText(unittest.TestCase):
    def test_says_many_shows_and_the_note(self) -> None:
        self.assertEqual(eventpage.row_text(event(), 1), "new comment")
        self.assertEqual(eventpage.row_text(event(), 3), "3 comments")
        self.assertEqual(eventpage.row_text(event(note="waits for the author"), 2), "2 comments, waits for the author")
        run = event(says="failed", many="failed {n} times", shows="failed on {note}", note="main")
        self.assertEqual(eventpage.row_text(run, 1), "failed on main")
        self.assertEqual(eventpage.row_text(run, 4), "failed 4 times, main")
        self.assertEqual(eventpage.row_text(dict(run, note=""), 1), "failed")

    def test_a_note_from_outside_is_cut_and_its_braces_are_text(self) -> None:
        text = eventpage.row_text(event(note=HOSTILE), 1)
        self.assertIn("<img", text)
        self.assertIn("{note}", text)
        self.assertLessEqual(len(eventpage.row_text(event(note=LONG), 1)), sources.NAME_CHARS + 20)

    def test_a_row_of_the_page_has_local_time_a_hover_and_no_env_none(self) -> None:
        row = eventpage._object_row(event(job=HOSTILE, author=LONG), datetime.now().date().isoformat())
        self.assertEqual((row["name"], row["at"], row["icon"], row["dot"]), (HOSTILE, "13:05", "reply", "none"))
        self.assertEqual(row["word"], say("events.watch.told"))
        self.assertEqual([one["op"] for one in row["acts"]], ["start", "dismiss"])
        tip = dict(row["tip"])
        self.assertEqual(tip[say("events.ui.tip.connection")], "work")
        self.assertEqual(len(tip[say("events.ui.tip.who")]), eventpage.AUTHOR_CHARS)

    def test_a_started_row_links_its_task_and_has_no_word(self) -> None:
        row = eventpage._object_row(event(state="started", out="events.out.working", task="ado-300118", acts=[]), datetime.now().date().isoformat())
        self.assertEqual((row["task"], row["word"], row["dot"], row["acts"]), ("ado-300118", "", "run", []))

    def test_a_job_keeps_its_words_and_an_object_is_said_as_one(self) -> None:
        self.assertEqual(eventpage._sentence(event()), say("events.object.what", label="Azure DevOps", name="300118", text="new comment", connection="work"))


class Blocks(BoxCase):
    def block(self, events: List[Dict[str, Any]] = [], on: bool = True, views: Any = None, kept: Any = None) -> Dict[str, Any]:
        watch = {"source": SOURCE, "label": "Azure DevOps", "on": on, "can": True, "why": "", "from": "08:00", "to": "18:00", "every_seconds": 900}
        if views is None:
            views = [self.view()]
        return eventpage._block(self.box, watch, SPEC, {"sources": views, "events": events}, kept or {}, datetime.now().timestamp())

    def view(self, **more: Any) -> Dict[str, Any]:
        moment = today(14, 30).timestamp()
        return dict({"source": SOURCE, "key": "ado/news|work", "connection": "work", "dot": "", "fails": 0, "good_at": moment, "looked_at": moment, "failing_since": 0, "why": "", "detail": ""}, **more)

    def test_off(self) -> None:
        found = self.block(on=False)
        self.assertEqual((found["head"], found["trouble"], found["foot"]["last"]), (say("events.watch.off"), "", ""))
        self.assertEqual(found["sub"], say("events.watch.about", kinds=say("events.watch.comma").join(("work item", "pipeline"))))

    def test_the_first_look_and_no_look_yet(self) -> None:
        first = self.block(kept={"ado/news|work": {"baseline_at": today(14, 30).timestamp()}})
        self.assertEqual((first["head"], first["sub"]), (say("events.watch.watching"), say("events.watch.first")))
        none = self.block(views=[self.view(looked_at=0, good_at=0)])
        self.assertEqual(none["sub"], say("events.watch.not_yet"))

    def test_new_today_and_nothing_new(self) -> None:
        self.assertEqual(self.block([event()])["head"], say("events.watch.new.one", n=1))
        self.assertEqual(self.block([event(), event(id="e-2")])["head"], say("events.watch.new", n=2))
        self.assertEqual(self.block([], kept={"ado/news|work": {"baseline_at": 1}})["head"], say("events.watch.nothing"))

    def test_no_answer_says_since_when_nothing_is_known(self) -> None:
        found = self.block(views=[self.view(dot="bad", fails=3, good_at=today(13, 45).timestamp())])
        self.assertEqual(found["head"], say("events.watch.no_answer.head"))
        self.assertIn(say("events.watch.unknown", at="13:45"), found["trouble"])
        self.assertEqual(found["foot"]["last"], say("events.watch.tried", at="14:30"))

    def test_one_failed_look_is_not_nothing_new(self) -> None:
        self.assertEqual(self.block(views=[self.view(fails=1)])["head"], say("events.watch.watching"))

    def test_no_connection(self) -> None:
        self.assertEqual(self.block(views=[])["trouble"], say("events.switch.no_connection"))

    def test_many_the_newest_first_and_the_rest_counted(self) -> None:
        events = [event(id=f"e-{n}", job=f"{n}", at=utc(today(8, n))) for n in range(14)]
        found = self.block(events)
        self.assertEqual((len(found["rows"]), found["fold"], found["more"]), (14, eventpage.FOLD, say("events.watch.more", n=14 - eventpage.FOLD)))
        self.assertEqual(found["rows"][0]["name"], "13")

    def test_an_old_event_stays_only_while_it_needs_the_person(self) -> None:
        old = event(day="2000-01-01", need=False)
        self.assertEqual(self.block([old])["rows"], [])
        self.assertEqual(len(self.block([dict(old, need=True)])["rows"]), 1)

    def test_without_a_source_with_a_switch_of_its_own_there_is_no_block(self) -> None:
        self.assertEqual(eventpage.watch_blocks(None), [])
        self.assertEqual(eventpage.watch_blocks(self.box), [])
        self.assertEqual(eventpage.dot(self.box), {"dot": "", "lines": []})


class FollowWords(unittest.TestCase):
    def setUp(self) -> None:
        patch = mock.patch.object(superfollow, "declared", lambda root: {SOURCE: SPEC})
        patch.start()
        self.addCleanup(patch.stop)

    def test_the_tray_words_of_an_outside_row(self) -> None:
        now = datetime.now()
        items = [{"id": "L1", "task": "", "wait": "outside", "on": "run:9120", "source": SOURCE, "next": utc(today(15, 10)), "ends": utc(now + timedelta(days=3)), "looks": 1, "failed": True},
                 {"id": "L2", "task": HOSTILE, "wait": "done", "opened": utc(now)}]
        first, other = superfollow.tray(None, {"items": items})["items"]
        self.assertEqual((first["label"], first["icon"], first["until"], first["when"], first["bad"]),
                         ("Run 9120", "ban", say("super.follow.until.run"), say("super.follow.looks.at", at="15:10"), say("super.follow.tray.failed")))
        self.assertIn(say("super.follow.tray.looked.one", n=1), first["tip"])
        self.assertEqual(other, items[1])

    def test_why_the_super_agent_woke(self) -> None:
        entries = [{"wait": "done", "task": "orders-late-rca", "end": "delivered", "at": utc(today(14, 52))},
                   {"wait": "outside", "on": "item:300118", "source": SOURCE, "whats": ["comment"], "happened": utc(today(15, 25)), "at": utc(today(15, 30))},
                   {"wait": "done", "task": HOSTILE, "end": HOSTILE, "at": "not a time"}, "junk"]
        done, outside, odd = superfollow.woke(None, entries)
        self.assertEqual(done["text"], say("super.follow.woke.delivered", task="orders-late-rca") + " · 14:52")
        self.assertEqual((outside["text"], outside["icon"]), ("Ticket 300118 · new comment · 15:25", "reply"))
        self.assertEqual(odd["text"], say("super.follow.woke.stopped", task=HOSTILE))

    def test_the_line_names_the_thing_and_why_nobody_looked(self) -> None:
        line = superfollow.line_of({"end": "news", "on": "pr:482", "source": SOURCE, "connection": "work", "task": "", "count": 1}, mock.sentinel.root, "credits")
        self.assertEqual(line["text"], say("super.follow.line.news", thing="PR 482", connection="work", n=1) + " " + say("super.follow.why.credits"))


class Manifest(unittest.TestCase):
    KIND = {"label": "Work item", "goal": "Read it", "kind": "qa", "playbooks": ["a"], "ask": ["x"]}

    def kind_ok(self, **more: Any) -> bool:
        with mock.patch.object(sources, "_commands_ok", lambda listed: True):
            return sources._kind_ok("comment", dict(self.KIND, **more), {"a": None})

    def test_many_and_shows_are_text_with_their_own_hole_only(self) -> None:
        self.assertTrue(self.kind_ok(many="{n} comments", shows="on {note}"))
        for bad in ({"many": "{note}"}, {"shows": "{n}"}, {"many": 3}, {"shows": None}):
            self.assertFalse(self.kind_ok(**bad), bad)

    def test_the_names_of_the_forms(self) -> None:
        follow = {"command": "look {of}", "of": {"item": r"\d+"}}
        self.assertTrue(sources._follow_ok(dict(follow, names={"item": "Ticket"})))
        for bad in ({"pr": "PR"}, {"item": " "}, {"item": 1}, ["Ticket"]):
            self.assertFalse(sources._follow_ok(dict(follow, names=bad)), bad)


if __name__ == "__main__":
    unittest.main()
