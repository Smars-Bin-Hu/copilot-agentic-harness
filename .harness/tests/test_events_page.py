"""The Super page of the event inbox (`modules/task/eventpage.py`, `web/events.js`): the words Python sends for the chip, the list and the notes, and how the page hangs them in."""

from __future__ import annotations

import json
import re
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from test_boardserve import ServeCase
from test_eventbox import BoxCase, FakeBoard

from core import tasks, unattended
from core.messages import text as say
from modules.task import boardserve, boardtopics, chatlive, chatnew, chatrounds, chatsend, eventbox, eventpage, promptsource, superview, taskboard, taskhtml, tasklife, taskpropose

WEB = Path(taskhtml.__file__).resolve().parent / "web"


class Watched(BoxCase):
    def jobs(self, count: int) -> list:
        names = self.names(count)
        self.clock.now += 300
        self.box.look()  # a new list only marks what is there
        return names


class Marks(Watched):
    def marks(self):
        found = eventpage.marks(self.box)
        self.assertIsNotNone(found)
        return found

    def test_with_events_off_the_view_of_the_super_page_holds_nothing_of_them(self) -> None:
        self.fail_job()
        self.decide("notify")
        self.policy(on=False)
        self.assertIsNone(eventpage.marks(self.box))
        board = FakeBoard(self.root)
        board.eventbox = self.box
        with mock.patch.object(boardtopics.superview, "build", return_value={"items": [], "mates": []}), mock.patch.object(boardtopics.superfacts, "put"):
            board.rows, board.brain = lambda: {"rows": []}, mock.Mock()
            self.assertNotIn("eventui", boardtopics.super_view(board))
            self.policy(on=True)
            self.assertEqual(boardtopics.super_view(board)["eventui"]["chip"]["n"], "1")

    def test_the_chip_is_amber_for_a_person_red_for_a_source_that_fails_and_bare_otherwise(self) -> None:
        chip = self.marks()["chip"]
        self.assertEqual((chip["n"], chip["quiet"], chip["dot"]), ("0", True, ""))
        self.runner.code = 1
        for _ in range(3):
            self.clock.now += 300
            self.box.look()
        chip = self.marks()["chip"]
        self.assertEqual(chip["dot"], "bad")
        self.assertIn("orders-prod: " + say("events.ui.src.bad"), chip["tip"])
        self.runner.code = 0
        self.fail_job()
        self.decide("notify")
        chip = self.marks()["chip"]
        self.assertEqual((chip["n"], chip["quiet"], chip["dot"]), ("1", False, "hot"))
        self.assertIn(say("events.ui.chip.need", n=1), chip["tip"])

    def test_a_started_a_held_and_a_told_event_are_notes_and_an_ignored_one_is_none(self) -> None:
        names = self.jobs(4)
        for name, choice in zip(names, ("start", "notify", "ignore", "notify")):
            self.fail_job(name)
            self.decide(choice, turn="t-" + name)
        self.open_task(next(one for one in self.events() if one["name"] == names[0]))
        self.box.follow()
        self.box.act(next(one for one in self.events() if one["name"] == names[3])["id"], "dismiss")
        notes = {one["job"]: one for one in self.marks()["notes"]}
        self.assertEqual(sorted(notes), [names[0], names[1], names[3]])
        started, told, gone = notes[names[0]], notes[names[1]], notes[names[3]]
        self.assertEqual((started["label"], started["acts"], started["open"], bool(started["task"])), (say("events.ui.note.label.started"), [], say("super.open"), True))
        self.assertEqual((told["label"], [one["op"] for one in told["acts"]], told["dot"], told["settled"]), (say("events.ui.note.label.told"), ["start", "dismiss"], "hot", False))
        self.assertIn("PROD load", told["reason"])
        self.assertEqual((gone["acts"], gone["settled"]), ([], True))
        self.assertIn(say("events.out.dismissed"), gone["text"])

    def test_a_held_event_stays_a_note_after_midnight_and_a_settled_one_does_not(self) -> None:
        names = self.jobs(2)
        self.policy(tasks_per_day=0)
        self.fail_job(names[0])
        self.decide("start", turn="a")
        self.fail_job(names[1])
        self.decide("notify", turn="b")
        self.box.act(self.events()[1]["id"], "dismiss")
        self.clock.now += 86400
        (note,) = self.marks()["notes"]
        self.assertEqual((note["job"], note["label"]), (names[0], say("events.ui.note.label.held")))
        self.assertIn(say("events.why.cap_day"), note["text"])


class Settings(Watched):
    """Settings, Automation: the Events pick and the line under it (`view.switch` of /api/events)."""

    def pick(self):
        return eventpage.full(self.box)["view"]["switch"]

    def test_c1_the_pick_has_a_place_of_its_own_and_calls_the_switch(self) -> None:
        script = (WEB / "settings.js").read_text(encoding="utf-8")
        you = script[script.index("function youSection("):]
        self.assertNotIn("eventsPick", you[: you.index("\n      }\n")])
        self.assertIn("env.inside([eventsPick(env), FLOWS.part(env.live)]);", script)
        self.assertIn('const SECTIONS = ["you", "computer", "packs", "connections", "automation"];', script)
        self.assertIn("WIZARD.seg(words.label, [true, false], words.on", script)
        self.assertIn('ACTIONS.call("/api/events/switch", {on})', script)
        self.assertIn("mount, seg,", (WEB / "wizard.js").read_text(encoding="utf-8"))
        self.assertEqual((self.pick()["label"], self.pick()["on"], self.pick()["can"]), (say("events.ui.title"), True, True))

    def test_c2_the_line_says_what_is_watched_on_and_off(self) -> None:
        jobs, conns = say("events.ui.jobs.one", n=1), say("events.switch.conns.one", n=1)
        watched = eventpage.full(self.box)["sources"]
        count = sum(view["names"] for view in watched)
        jobs = say("events.ui.jobs" if count != 1 else "events.ui.jobs.one", n=count)
        self.assertEqual((self.pick()["line"], self.pick()["hot"], self.pick()["fix"]), (say("events.switch.line", jobs=jobs, connections=conns), False, None))
        self.policy(on=False)
        self.assertEqual((self.pick()["on"], self.pick()["can"], self.pick()["line"]), (False, True, say("events.switch.line.off", jobs=jobs, connections=conns)))

    def test_c3_a_switch_that_cannot_go_on_says_why_with_one_button_to_the_page_that_fixes_it(self) -> None:
        self.policy(on=False)
        for why, fix in (("events.switch.no_kb", {"sec": "kb", "label": say("settings.p.packs")}), ("events.switch.no_row", {"sec": "kb", "label": say("settings.p.packs")}), ("events.switch.no_super", None)):
            with mock.patch.object(self.box, "_cannot", return_value=why):
                found = self.pick()
            self.assertEqual((found["can"], found["hot"], found["line"], found["fix"]), (False, True, say("events.switch.not_ready", why=say(why)), fix))
        script = (WEB / "settings.js").read_text(encoding="utf-8")
        self.assertIn("if (!words.can) pick.firstChild.disabled = true;", script)
        self.assertIn("env.jump(words.fix.sec)", script)

    def test_c4_a_switch_that_is_refused_answers_with_words_and_one_that_goes_on_brings_the_chip(self) -> None:
        self.policy(on=False)
        self.assertIsNone(eventpage.marks(self.box))
        with mock.patch.object(self.box, "_cannot", return_value="events.switch.no_row"):
            self.assertEqual(eventpage.refusal(self.box.switch(True))["text"], say("events.switch.no_row"))
        before = self.box.version
        self.assertTrue(self.box.switch(True)["ok"])
        self.assertGreater(self.box.version, before)
        self.assertIsNotNone(eventpage.marks(self.box))
        self.assertIn("eventpage.refusal(board.eventbox.switch(", Path(boardserve.__file__).read_text(encoding="utf-8"))


class NightOnTheScreens(Watched):
    """A night crosses midnight: what happened before it stays on the screens until the hours begin again."""

    def at(self, day: int, hour: int, minute: int = 0) -> None:
        self.clock.now = datetime(2026, 12, day, hour, minute).timestamp()

    def test_the_event_of_the_evening_is_still_counted_and_noted_after_midnight(self) -> None:
        self.policy(**{"from": "22:00", "to": "08:00"})
        self.names(3)
        self.at(24, 22)
        self.box.look()
        self.fail_job("Job 001")
        self.decide("ignore")
        self.fail_job("Job 002")
        self.decide()
        for day, hour, count in ((24, 23, "2"), (25, 3, "2"), (25, 15, "2"), (25, 22, "0")):
            with self.subTest(day=day, hour=hour):
                self.at(day, hour)
                found = eventpage.marks(self.box)
                self.assertEqual((found["chip"]["n"], len(found["notes"]) > 0), (count, count != "0"))

    def test_the_words_say_whether_the_board_looks_now(self) -> None:
        self.policy(**{"from": "22:00", "to": "08:00"})
        for hour, words in ((23, say("events.ui.watching.on", at="08:00")), (12, say("events.ui.watching.off", at="22:00"))):
            self.at(25, hour)
            view = eventpage.full(self.box)["view"]
            self.assertEqual(view["foot"], words)
            self.assertEqual((view["switch"]["hours"]["from"], view["switch"]["hours"]["to"]), ("22:00", "08:00"))
        self.assertEqual(eventpage.refusal(self.box.set_hours("25:00", "08:00"))["text"], say("events.switch.hours"))

    def test_the_settings_page_sends_both_times_and_shows_a_refusal(self) -> None:
        code = (WEB / "settings.js").read_text(encoding="utf-8")
        self.assertIn('ACTIONS.call("/api/events/switch", {from: from.value, to: to.value})', code)
        self.assertIn("eventpage.refusal(board.eventbox.set_hours(", Path(boardserve.__file__).read_text(encoding="utf-8"))


class ListWords(Watched):
    def test_a_row_says_its_step_error_choice_and_why_it_was_held_and_only_a_held_or_told_row_has_buttons(self) -> None:
        names = self.jobs(3)
        self.policy(tasks_per_day=0)
        self.fail_job(names[0], message='<img src=x onerror=alert(1)> "q" & z')
        self.decide("start", turn="a")
        self.fail_job(names[1])
        self.decide("ignore", turn="b")
        self.fail_job(names[2])
        rows = {one["job"]: one["view"] for one in eventpage.full(self.box)["events"]}
        held = rows[names[0]]
        tip = dict((label, value) for label, value in held["tip"])
        self.assertEqual(tip[say("events.ui.tip.error")], '<img src=x onerror=alert(1)> "q" & z')  # the text as it is: the page sets it as text
        self.assertEqual(tip[say("events.ui.tip.step")], "2")
        self.assertIn("fakejobs-rca", tip[say("events.ui.tip.chose")])
        self.assertEqual(tip[say("events.ui.tip.held")], say("events.why.cap_day"))
        self.assertEqual((held["env"], held["out"], [one["op"] for one in held["acts"]]), ("PROD", say("events.out.held"), ["start", "dismiss"]))
        self.assertEqual((rows[names[1]]["acts"], rows[names[2]]["acts"]), ([], []))

    def test_the_head_says_the_caps_the_sources_and_an_empty_day(self) -> None:
        page = eventpage.full(self.box)
        self.assertEqual([one["value"] for one in page["view"]["caps"]], ["0/3", "0/2"])
        self.assertEqual((page["view"]["empty"], page["view"]["foot"]), (say("events.ui.empty"), say("events.ui.watching.always")))
        account = lambda: dict(eventpage.full(self.box)["sources"][0]["view"]["tip"])[say("events.ui.tip.account")]
        self.assertEqual(account(), say("events.ui.account.open"))
        self.connect("orders-prod", access="read-only")
        self.assertEqual(account(), say("events.ui.account.read_only"))
        self.runner.code = 1
        for _ in range(3):
            self.clock.now += 300
            self.box.look()
        tip = dict(eventpage.full(self.box)["sources"][0]["view"]["tip"])
        self.assertTrue(tip[say("events.ui.tip.why")].startswith(say("sources.exit")))
        self.assertIn("3", tip[say("events.ui.tip.look")])
        self.assertIn(say("events.ui.tip.good"), tip)

    def test_a_refusal_of_start_or_dismiss_comes_with_its_words(self) -> None:
        self.assertEqual(eventpage.refusal(self.box.act("e-999999", "start"))["text"], say("events.act.gone"))
        self.assertEqual(eventpage.refusal({"ok": True}), {"ok": True})


class Wiring(unittest.TestCase):
    def test_the_served_board_loads_the_files_before_super_and_a_saved_board_does_not(self) -> None:
        with mock.patch.object(taskhtml, "build", side_effect=lambda skeleton, scripts, *rest, **more: scripts):
            served, saved = taskhtml.board_page([], "now", serve={"actions": []}), taskhtml.board_page([], "now")
        self.assertLess(served.index("events.js"), served.index("super.js"))
        self.assertNotIn("events.js", saved)
        self.assertIn(".ev-chip{", taskhtml.build("board.html", ["common.js", "events.js"], "t", {}))

    def test_every_word_the_script_names_is_there_in_both_languages_and_reaches_the_page(self) -> None:
        script = (WEB / "events.js").read_text(encoding="utf-8")
        keys = set(re.findall(r'\bt\("([a-z_.]+)"\)', script)) | {"events.ui.failed"}
        for lang in ("en", "zh"):
            table = json.loads((Path(taskhtml.messages.__file__).parent / f"messages.{lang}.json").read_text(encoding="utf-8"))
            self.assertEqual(sorted(key for key in keys if key not in table), [], lang)
        self.assertEqual(sorted(key for key in keys if key not in taskhtml.page_text()), [])

    def test_text_from_outside_is_never_markup_and_the_script_keeps_no_time_of_its_own(self) -> None:
        script = (WEB / "events.js").read_text(encoding="utf-8")
        for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "setTimeout", "setInterval"):
            self.assertNotIn(banned, script)


class RunCase(Watched):
    """A task an event started, as `task new` leaves it: the mark on its session and `unattended: {event}` on the task."""

    def run_task(self, **extra) -> tuple:
        extra.setdefault("round", 1)
        self.fail_job()
        self.decide()
        event = self.events()[0]
        session = self.open_task(event, unattended={"event": event["id"]}, **extra)
        self.box.follow()
        return event, session, f"{tasks.TASKS_DIR}/{event['planned']}"

    def refuse(self, session: str, count: int) -> None:
        for number in range(count):
            unattended.refused(self.root, session, {"tool": "Bash", "what": f"call {number}", "why": "approval"}, self.clock.now)

    def desk(self, task: str):
        return eventpage.desk_mark(self.root, tasks.read(self.root, task), self.clock.now)


class BoardRow(RunCase):
    def test_b1_the_row_of_a_task_an_event_started_carries_the_words_of_its_bolt(self) -> None:
        event, session, task = self.run_task()
        rows = {row["name"]: row for row in taskboard.board_rows(self.root, False)[0]["tasks"]}
        words = rows[event["planned"]]["by_event"]["words"]
        self.assertIn(event["name"], words)
        self.assertIn("orders-prod", words)
        self.assertIn(say("events.run.alone"), words)
        unattended.clear(self.root, session)  # a person replied: still started by an event, no longer unattended
        words = eventpage.row_mark(self.root, tasks.read(self.root, task), self.clock.now)["words"]
        self.assertEqual((event["name"] in words, say("events.run.alone") in words), (True, False))
        self.assertIsNone(eventpage.row_mark(self.root, {"status": "open", "session_id": session}))
        script = (WEB / "board.js").read_text(encoding="utf-8")
        self.assertIn('class: "sdw-mark ev-mark"', script)
        self.assertIn('uiIcon("bolt", 14)) : null, row.by_event', script)

    def test_b1_a_row_that_left_the_list_still_says_an_event_started_it(self) -> None:
        self.assertIn(say("events.run.started.bare"), eventpage.row_mark(self.root, {"unattended": {"event": "e-999999"}})["words"])


class TaskPage(RunCase):
    def test_b2_the_chip_says_what_unattended_means_and_goes_when_a_person_takes_over(self) -> None:
        event, session, task = self.run_task()
        found = self.desk(task)
        self.assertEqual((found["chip"], found["tip"][1:]), (say("events.run.chip"), say("events.run.alone").split("\n")))
        self.assertIn(event["name"], found["tip"][0])
        unattended.clear(self.root, session)
        self.assertIsNone(self.desk(task))
        self.assertIsNone(eventpage.desk_mark(self.root, {"status": "open", "session_id": session}))
        script = (WEB / "desk.js").read_text(encoding="utf-8")
        self.assertIn("...runChip()] : null));", script)
        self.assertIn("desk.unattended]) :", script)  # the chips are drawn again when the mark changes

    def test_b3_the_first_message_and_its_round_are_marked_as_the_boards_for_an_event(self) -> None:
        text = eventbox.first_message({"connection": "orders-prod", "env": "prod", "name": "Job", "step": 2}, "fakejobs-rca")
        self.assertTrue(text.startswith(promptsource.EVENT_HEAD))
        sent = chatnew.first_message({"source": "", "name": "ev-job-1", "kind": "rca", "text": text, "lang": "en"})
        turn = lambda words: {"id": "t", "message": {"origin": {"kind": "user"}, "text": words}}
        self.assertEqual(chatlive.said_item(turn(sent))["event"], say("events.run.by"))
        plain = chatnew.first_message({"source": "", "name": "mine", "kind": "rca", "text": "look at the load", "lang": "en"})
        self.assertNotIn("event", chatlive.said_item(turn(plain)))
        self.assertNotIn("event", chatlive.said_item(turn(text)))  # typed by a person, without the board's head
        _event, _session, task = self.run_task()
        rows = chatrounds._faces(self.root, task, [{"n": 0, "at": "", "head": sent[:100] + "\u2026"}, {"n": 1, "at": "", "head": "and then?"}])  # noqa: SLF001
        self.assertEqual([row.get("event") for row in rows], [say("events.run.by"), None])
        live = (WEB / "live.js").read_text(encoding="utf-8")
        self.assertIn("FACES.eventFace(item.event)", live)
        self.assertIn('(item.event ? item.event : rec.su ? t("super.name")', live)  # a screen reader is not told that the person sent it
        self.assertIn('() => saidCard(rec), item.event || t("menu.you"))', live)  # the words are in a card the keyboard reaches
        self.assertIn('faceOf(said, "sm", item.event)', (WEB / "rounds.js").read_text(encoding="utf-8"))

    def test_b3_the_round_and_the_first_bubble_show_the_event_in_one_sentence(self) -> None:
        event, _session, task = self.run_task()
        sent = chatnew.first_message({"source": "", "name": event["planned"], "kind": "rca", "text": eventbox.first_message(event, "fakejobs-rca"), "lang": "en"})
        lead = say("events.run.head", job=event["name"], connection="orders-prod", env="PROD")
        (row,) = chatrounds._faces(self.root, task, [{"n": 0, "at": "", "head": sent[:100] + "\u2026"}])  # noqa: SLF001
        self.assertEqual(row["shown"], lead)
        (whole,) = chatrounds._faces(self.root, task, [{"n": 0, "at": "", "prompt": sent}], "prompt")  # noqa: SLF001
        self.assertEqual((whole["lead"], whole["prompt"], whole["shown"].startswith(promptsource.EVENT_HEAD)), (lead, sent, True))  # the text as sent stays
        board = mock.Mock(root=self.root)
        answer = boardserve.Board.with_event_head(board, task, {"items": [{"id": "a", "k": "me", "event": "x"}, {"id": "b", "k": "text"}]})
        self.assertEqual([item.get("lead") for item in answer["items"]], [lead, None])
        self.assertEqual(eventpage.head(self.root, {"unattended": {"event": "e-999999"}}), "")  # the row left the list: the whole message, as for any task
        self.assertIn("setText(rec.mlead, item.lead", (WEB / "live.js").read_text(encoding="utf-8"))
        self.assertIn("lead ? led(box, lead) : box", (WEB / "rounds.js").read_text(encoding="utf-8"))

    def test_b4_the_card_that_waits_says_how_many_calls_were_refused(self) -> None:
        _event, session, task = self.run_task(deliver=True)
        self.assertEqual(self.desk(task)["sentence"], say("events.run.delivered.none", n=0))
        self.refuse(session, 1)
        self.assertEqual(self.desk(task)["sentence"], say("events.run.delivered.one", n=1))
        self.refuse(session, 2)
        found = self.desk(task)
        self.assertEqual((found["sentence"], found["stopped"]), (say("events.run.delivered", n=3), None))
        script = (WEB / "desk.js").read_text(encoding="utf-8")
        self.assertIn('h("p", {class: "hint ev-need-p"}, desk.unattended.sentence)', script)

    def test_b5_a_run_that_stopped_itself_says_so_and_why(self) -> None:
        _event, session, task = self.run_task()
        self.assertEqual((self.desk(task)["stopped"], self.desk(task)["sentence"]), (None, say("events.run.waits.none", n=0)))
        self.refuse(session, 5)
        found = self.desk(task)
        self.assertEqual(found["stopped"], {"title": say("events.run.title.self"), "text": say("events.run.limit", n=5)})
        self.assertEqual(found["sentence"], "")
        script = (WEB / "desk.js").read_text(encoding="utf-8")
        self.assertIn("if (runStopped()) return stoppedCard(runStopped(), items, notes);", script)
        self.assertIn("|| runStopped()", script)

    def test_b5_a_run_out_of_time_and_one_the_board_ended(self) -> None:
        _event, session, task = self.run_task()
        self.clock.now += 86400
        self.assertEqual(self.desk(task)["stopped"]["title"], say("events.run.title.self"))
        self.assertIn(say("unattended.why.deadline"), self.desk(task)["stopped"]["text"])
        unattended.end(self.root, session, "restart", self.clock.now)
        self.assertEqual(self.desk(task)["stopped"]["title"], say("events.run.title.ended"))
        self.assertIn(say("unattended.why.restart"), self.desk(task)["stopped"]["text"])

    def waiting(self, task: str) -> tuple:
        row = next(one for one in taskboard.board_rows(self.root, False, served=("send",))[0]["tasks"] if task.endswith(one["name"]))
        return tasklife.waiting(self.root, task, tasks.read(self.root, task))["why"], row["state"], [one["action"] for one in row["actions"] if one["action"] == "answer"]

    def test_a_run_that_stopped_itself_waits_for_the_person_until_a_reply(self) -> None:
        _event, session, task = self.run_task()
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(unattended.time, "time", return_value=self.clock.now).start()  # the inbox's clock: the run's deadline is told by it
        self.assertEqual(self.waiting(task)[0], "")  # while it runs
        self.refuse(session, 5)
        self.assertEqual(self.waiting(task), ("stopped", "waiting", ["answer"]))
        self.assertTrue(tasklife.waits_for_person(tasklife.waiting_now(self.root, task, tasks.read(self.root, task))["why"]))
        self.assertEqual([one["why"] for one in superview.build({"rows": taskboard.board_rows(self.root, False)[0]["tasks"]}, None)["items"]], ["stopped"])
        self.box.person_spoke(Path(task).name)
        self.assertEqual(self.waiting(task)[0], "")

    def test_a_run_that_ran_out_of_time_waits_and_a_closed_or_delivered_one_does_not(self) -> None:
        _event, _session, task = self.run_task()
        data = tasks.read(self.root, task)
        with mock.patch.object(unattended.time, "time", return_value=self.clock.now + 86400):
            self.assertEqual(tasklife.waiting(self.root, task, data)["why"], "stopped")
            self.assertEqual(tasklife.waiting(self.root, task, dict(data, status="closed"))["why"], "")
            self.assertEqual(tasklife.waiting(self.root, task, dict(data, deliver={"at": "x"}))["why"], "")
            self.assertEqual(tasklife.waiting(self.root, task, {key: value for key, value in data.items() if key != "unattended"})["why"], "")  # an ordinary task reads as before

    def test_one_function_says_why_a_run_is_over(self) -> None:
        record = {"deadline": 100, "limit": 2, "refusals": 0}
        self.assertEqual([unattended.over(dict(record, **more), 50) for more in ({}, {"refusals": 2}, {"ended": "restart"}, {"broken": True})], ["", "refusals", "restart", "broken"])
        self.assertEqual(unattended.over(record, 100), "deadline")

    def test_b6_a_proposal_of_an_unattended_run_says_where_it_comes_from(self) -> None:
        event, session, task = self.run_task()
        with mock.patch.object(taskpropose, "session_task", return_value=task):  # the session state is the hooks' file: not what is tried here
            taskpropose.propose(self.root, "fix-load", "dev", "Make the load run once.", "", "", session)
        (card,) = taskpropose.view(tasks.read(self.root, task))
        self.assertEqual((card["origin"], card["origin_tip"]), (say("events.run.proposed"), say("events.run.proposed.tip")))
        (plain,) = taskpropose.view({"proposals": [{"id": "p1", "state": taskpropose.OPEN, "name": "x"}]})
        self.assertNotIn("origin", plain)
        self.assertIn("one.origin ? h(", (WEB / "propose.js").read_text(encoding="utf-8"))


class Words(ServeCase):
    def test_the_list_and_a_refusal_answer_with_words(self) -> None:
        cookie = self.pair()
        status, data, _ = self.request("POST", "/api/events", {}, cookie=cookie)
        self.assertEqual((status, data["view"]["title"], [one["icon"] for one in data["view"]["caps"]]), (200, say("events.ui.title"), ["list", "play"]))
        self.assertEqual(self.request("POST", "/api/events/act", {"id": "e-000001", "op": "start"}, cookie=cookie)[1]["text"], say("events.act.gone"))


if __name__ == "__main__":
    unittest.main()
