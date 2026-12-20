"""What the board may do itself for one finished super turn (1.9): the code-only guards (code does not read the person's words), the page's own questions, the dup and wait rules, the calls."""

from __future__ import annotations

import hashlib
import re
import unittest
from typing import Any, Dict, List, Optional

import support  # noqa: F401 - puts the engine on the path
from modules.task import superact, superexec
from test_superview import row

A, B, C, D = "orders-nightly-load", "billing-export-fix", "kb-sync-check", "report-columns-cleanup"
EVERY = ["approve-plan", "confirm-req", "approve-promote", "approve-action", "recover", "review extend", "review waive", "review dismiss", "autorun on", "task allow", "confirm",
         "pause", "resume", "close", "archive", "accept", "review set"]
SERVED = list(EVERY)
FOLDER = {"archive_to": "/archive"}
SAME = {"mode": "same", "round": 1}


def open_row(name: str, **more: Any) -> Dict[str, Any]:
    return row(name, **dict({"actions": [{"action": one, "command": "x"} for one in EVERY if one != "archive"], "todo_left": 0}, **more))


def closed_row(name: str, **more: Any) -> Dict[str, Any]:
    return row(name, **dict({"status": "closed", "actions": [{"action": "archive", "command": "x"}], "todo_left": 0, "reopen": SAME}, **more))


def act(task: str, action: str, **more: Any) -> Dict[str, Any]:
    return dict({"kind": "action", "task": task, "action": action}, **more)


def run(words: str, items: List[Any], rows: List[Dict[str, Any]], kind: str = "ask", **more: Any) -> List[Dict[str, Any]]:
    more.setdefault("facts", FOLDER)
    return superexec.decide(kind, words, items, rows, SERVED, "turn-1", **more)


def verdicts(found: List[Dict[str, Any]]) -> List[str]:
    return [entry["verdict"] for entry in found]



class GuardTests(unittest.TestCase):
    def test_a_task_the_words_do_not_name_is_pressed_when_the_agent_proposes_it(self) -> None:
        found = run("pause that one please", [act(A, "pause")], [open_row(A), open_row(B)])
        self.assertEqual((found[0]["verdict"], found[0]["why"]), ("do", ""))
        self.assertEqual(run("hello", [act(A, "pause")], [open_row(A)])[0]["verdict"], "do")

    def test_the_words_are_not_read_for_meaning(self) -> None:
        for words in ("how is " + A + "?", "did you archive " + A, "don't archive " + A, "archive " + A + " once the tests pass", A + " looks fine", "", "归档 " + A + " 吗"):
            self.assertEqual(run(words, [act(A, "archive")], [closed_row(A)])[0]["verdict"], "do", words)
        self.assertEqual(run("is " + A + " fine?", [act(A, "task link", ref="ado:9")], [open_row(A)])[0]["verdict"], "do")

    def test_a_question_sentence_with_an_order_is_a_do(self) -> None:
        for words in ("can you archive " + A + "?", "should we archive " + A, "要不要把 " + A + " 归档"):
            self.assertEqual(run(words, [act(A, "archive")], [closed_row(A)])[0]["verdict"], "do", words)

    def test_closed_rows_are_judged_by_the_checks_not_by_the_words(self) -> None:
        self.assertEqual(run("archive " + A, [act(A, "archive")], [closed_row(A)])[0]["verdict"], "do")
        self.assertEqual(run("reopen " + A, [{"kind": "reopen", "task": A, "text": "go on"}], [closed_row(A)])[0]["verdict"], "do")
        self.assertEqual(run("hi", [act(A, "pause")], [closed_row(A)])[0]["verdict"], "no")  # superact.check: the task is closed

    def test_chinese_words_work(self) -> None:
        self.assertEqual(run("把 " + A + " 归档", [act(A, "archive")], [closed_row(A)])[0]["verdict"], "do")
        self.assertEqual(run("暂停 " + A, [act(A, "pause")], [open_row(A)])[0]["verdict"], "do")

    def test_a_turn_that_is_not_an_ask_does_nothing(self) -> None:
        for kind in ("summary", "report", "stop", "other"):
            found = run("pause " + A, [act(A, "pause"), {"kind": "send", "task": A, "text": "x"}], [open_row(A)], kind=kind)
            self.assertEqual(verdicts(found), ["card", "card"], kind)
            self.assertEqual({entry["why"] for entry in found}, {"kind"})

    def test_a_new_chat_is_a_card_while_the_chat_is_bound(self) -> None:
        item = {"kind": "send", "task": A, "text": "go", "new_chat": True}
        found = run("tell " + A + " go", [item], [open_row(A, chat={"bound": True, "state": "idle"})])[0]
        self.assertEqual((found["verdict"], found["why"]), ("card", "new-chat"))
        self.assertEqual(run("tell " + A + " go", [item], [open_row(A)])[0]["verdict"], "do")

    def test_card_only_actions_stay_cards_even_when_named_with_the_word(self) -> None:
        rows = [open_row(A, autorun=False)]
        words = A + " approve-plan confirm-req approve-promote approve-action recover review extend waive dismiss autorun on allow confirm accept"
        items = [act(A, name) for name in ("approve-plan", "confirm-req", "approve-promote", "approve-action", "recover", "review extend", "review waive", "review dismiss", "autorun on", "task allow", "confirm")]
        items.append({"kind": "new", "name": "fresh-task", "task_kind": "dev", "text": "build it"})
        found = run(words, items, rows)
        self.assertEqual(verdicts(found), ["card"] * 12)
        self.assertNotIn("do", verdicts(found))

    def test_a_proposal_that_is_not_ok_is_a_no_with_the_checks_reason(self) -> None:
        found = run("pause " + A, [act("ghost", "pause"), act(A, "fly"), None], [open_row(A)])
        self.assertEqual([(one["verdict"], one["why"]) for one in found], [("no", "unknown"), ("no", "kind"), ("no", "bad")])

    def test_limits_follow_the_board(self) -> None:
        found = run("rename " + A, [act(A, "rename", title="x" * 81)], [open_row(A)])
        self.assertEqual((found[0]["verdict"], found[0]["why"]), ("no", "title"))
        found = run("set " + A + " review to 6", [act(A, "review set", n=6)], [open_row(A)])
        self.assertEqual((found[0]["verdict"], found[0]["why"]), ("no", "n"))
        self.assertEqual(run("set " + A + " review to 6", [act(A, "review set", n=6)], [open_row(A)], max_checks=7)[0]["verdict"], "do")

    def test_twelve_items_are_read_and_thirteen_are_a_bad_block(self) -> None:
        item = act(A, "pause")
        self.assertEqual(verdicts(run("pause " + A, [item] * 12, [open_row(A)])), ["do"] + ["no"] * 11)  # twelve are read; the same item again is pressed once (review round 2: `dup`)
        found = run("pause " + A, [item] * 13, [open_row(A)])
        self.assertEqual((len(found), set(verdicts(found)), {one["why"] for one in found}), (13, {"no"}, {"bad"}))

    def test_nothing_is_dropped_and_nothing_raises(self) -> None:
        found = run("pause " + A, [act(A, "pause"), 5, {"kind": "send"}, "x"], [open_row(A)])
        self.assertEqual((len(found), found[0]["verdict"]), (4, "do"))
        self.assertEqual(superexec.decide("ask", None, None, [], None, "t"), [])
        self.assertEqual(run("pause " + A, [act(A, "pause")], None)[0]["verdict"], "no")  # type: ignore[arg-type]


class SaveReportTests(unittest.TestCase):
    def test_a_save_report_is_a_do_with_the_one_call_open_or_closed(self) -> None:
        for words in (f"save {A} as an HTML report", f"把 {A} 存成报告"):
            for one in (open_row(A), closed_row(A)):
                found = run(words, [act(A, "save report")], [one])[0]
                self.assertEqual((found["verdict"], found["calls"]), ("do", [{"path": "/api/report/save", "body": {"task": A}}]), (words, one["status"]))

    def test_a_summary_turn_presses_nothing(self) -> None:
        self.assertEqual(run(f"report {A}", [act(A, "save report")], [open_row(A)], kind="summary")[0]["why"], "kind")


class AllTests(unittest.TestCase):
    NAMES = (A, B, C, D)

    def test_all_is_one_item_per_task_and_each_is_a_do(self) -> None:
        found = run("accept all", [act(name, "accept") for name in self.NAMES], [open_row(name) for name in self.NAMES])
        self.assertEqual(verdicts(found), ["do"] * 4)
        self.assertEqual([one["calls"][0]["body"]["task"] for one in found], list(self.NAMES))
        send = lambda name: {"kind": "send", "task": name, "text": "write the log"}  # noqa: E731
        self.assertEqual(verdicts(run("tell all of them to write the log", [send(name) for name in self.NAMES], [open_row(name) for name in self.NAMES])), ["do"] * 4)

    def test_the_same_item_twice_is_pressed_once(self) -> None:
        found = run("pause all", [act(A, "pause"), act(A, "pause")], [open_row(A)])
        self.assertEqual([(one["verdict"], one["why"]) for one in found], [("do", ""), ("no", "dup")])


class DialogTests(unittest.TestCase):
    def one(self, words: str, item: Any, a_row: Dict[str, Any], **more: Any) -> Dict[str, Any]:
        return run(words, [item], [a_row], **more)[0]

    def test_accept_and_close_with_held_calls_are_cards(self) -> None:
        held = {"super": {"calls": [{"code": "k1"}]}}
        for action in ("accept", "close"):
            found = self.one(f"{action} {A}", act(A, action), open_row(A, **held))
            self.assertEqual((found["verdict"], found["why"]), ("card", "held"))
        self.assertEqual(self.one("accept " + A, act(A, "accept"), open_row(A, why="outbox"))["why"], "held")
        self.assertEqual(self.one("accept " + A, act(A, "accept"), open_row(A))["verdict"], "do")

    def test_close_with_steps_left_is_a_card(self) -> None:
        found = self.one("close " + A, act(A, "close"), open_row(A, todo_left=2))
        self.assertEqual((found["verdict"], found["why"]), ("card", "todo"))
        found = self.one("close " + A + " and task-b, archive task-c", act(A, "close", text="the person dropped it"), open_row(A))
        self.assertEqual((found["verdict"], found[ "calls"]), ("do", [{"path": "/api/close", "body": {"task": A, "reason": "the person dropped it"}}]))  # B2: the agent's reason, never the person's sentence (it speaks to Super and names other tasks)

    def test_archive_without_a_remembered_folder_is_a_card(self) -> None:
        for facts in ({}, {"archive_to": ""}, {"archive_to": "  "}, None):
            found = self.one("archive " + A, act(A, "archive"), closed_row(A), facts=facts)
            self.assertEqual((found["verdict"], found["why"]), ("card", "no-folder"), facts)

    def test_reopen_by_mode(self) -> None:
        item = {"kind": "reopen", "task": A, "text": "again"}
        found = self.one("reopen " + A, item, closed_row(A, reopen={"mode": "new", "round": 1}))
        self.assertEqual((found["verdict"], found["why"]), ("card", "reopen-new"))
        found = self.one("reopen " + A, item, closed_row(A, reopen={"mode": "refused", "round": 1, "why": "partial"}))
        self.assertEqual((found["verdict"], found["why"]), ("no", "reopen-refused"))
        for unknown in (None, {}, {"mode": "?"}):
            self.assertEqual(self.one("reopen " + A, item, closed_row(A, reopen=unknown))["why"], "reopen-unknown")
        found = self.one("reopen " + A, item, closed_row(A, reopen=None), facts={"reopen": {A: {"mode": "same", "round": 3}}})
        self.assertEqual(found["calls"][0]["body"]["seen"], {"mode": "same", "round": 3})
        found = self.one("reopen " + A + " and check it", dict(item, checks=2), closed_row(A, reopen={"mode": "new", "round": 1}))
        self.assertEqual(found["verdict"], "do")  # checks above 0 leave the task closed: no new round
        self.assertEqual(found["calls"][0]["body"]["checks"], 2)

    def test_pause_of_a_working_task_is_a_card(self) -> None:
        found = self.one("pause " + A, act(A, "pause"), open_row(A, state="working"))
        self.assertEqual((found["verdict"], found["why"]), ("card", "working"))
        self.assertEqual(self.one("pause " + A, act(A, "pause"), open_row(A, chat={"bound": True, "state": "busy"}))["why"], "working")

    def test_send_to_a_paused_task_is_resume_then_send(self) -> None:
        found = self.one("tell " + A + " to use the new schema", {"kind": "send", "task": A, "text": "use the new schema"}, open_row(A, paused_since="2026-11-01T00:00:00+00:00", chat={"bound": True, "state": "idle"}))
        self.assertEqual(found["verdict"], "do")
        self.assertEqual(found["calls"], [{"path": "/api/act", "body": {"action": "resume", "task": A, "step": "act"}, "wait": "unpaused"},
                                          {"path": "/api/super/send", "body": {"task": A, "text": "use the new schema"}}])

    def test_send_to_a_task_with_no_chat_asks_for_a_new_chat(self) -> None:
        found = self.one("tell " + A + " go", {"kind": "send", "task": A, "text": "go"}, open_row(A))
        self.assertEqual(found["calls"][-1]["body"], {"task": A, "text": "go", "new_chat": True})

    def test_send_to_a_task_waiting_on_its_own_question_carries_the_text_the_card_shows(self) -> None:  # 1.10 (the person, 2026-12-11): Super restates; the person's sentence is not sent
        words = "tell " + A + " to use the second option"
        item = {"kind": "send", "task": A, "fields": {"goal": "the model's own goal", "scope": "s", "done": "d"}, "text": "the model's text"}
        for why in ("question", "asking", "stopped", None):
            found = self.one(words, item, open_row(A, why=why, chat={"bound": True, "state": "idle"}))
            self.assertEqual((found["verdict"], found["calls"][-1]["body"]["text"]), ("do", "Goal: the model's own goal\nScope: s\nDone when: d"), why)
            self.assertEqual(found["calls"][-1]["body"]["text"], found["proposal"]["text"], why)

    def test_go_on_to_both_waiting_tasks_sends_what_super_wrote(self) -> None:  # walk W7-02 / W3-10: one task got the person's whole sentence, the card said "Go on."
        words = "tell both waiting tasks to go on, \u7ee7\u7eed"
        items = [{"kind": "send", "task": A, "text": "Go on."}, {"kind": "send", "task": B, "text": "\u7ee7\u7eed"}]
        found = run(words, items, [open_row(A, why="stopped", chat={"bound": True, "state": "idle"}), open_row(B, why="question", chat={"bound": True, "state": "idle"})])
        self.assertEqual([one["verdict"] for one in found], ["do", "do"])
        self.assertEqual([one["calls"][-1]["body"]["text"] for one in found], ["Go on.", "\u7ee7\u7eed"])
        self.assertEqual([one["calls"][-1]["body"]["text"] for one in found], [one["proposal"]["text"] for one in found])  # the card's text is what is sent
        self.assertEqual(run("", items[:1], [open_row(A, why="stopped", chat={"bound": True, "state": "idle"})])[0]["verdict"], "do")  # no words of the person needed (the old "words" card)

    def test_send_with_fields_builds_the_text(self) -> None:
        found = self.one("ask " + A + " to fix it", {"kind": "send", "task": A, "fields": {"goal": "fix it"}, "text": "ignored"}, open_row(A, chat={"bound": True, "state": "idle"}))
        self.assertEqual(found["calls"], [{"path": "/api/super/send", "body": {"task": A, "text": "Goal: fix it"}}])

    def test_a_dismiss_without_known_codes_is_a_card(self) -> None:
        found = self.one("dismiss the held call of " + A, act(A, "dismiss action"), open_row(A, why="outbox"))
        self.assertEqual((found["verdict"], found["why"]), ("card", "codes"))


class PickTests(unittest.TestCase):
    def test_a_pick_is_a_card_never_do(self) -> None:
        found = run("pause the nightly one", [{"kind": "pick", "ref": "the nightly one", "tasks": [A, B]}], [open_row(A), open_row(B)])
        self.assertEqual((found[0]["verdict"], found[0]["why"]), ("card", "pick"))
        self.assertEqual(found[0]["calls"], [])

    def test_a_pick_with_an_unknown_task_is_a_no(self) -> None:
        found = run("x", [{"kind": "pick", "ref": "x", "tasks": [A, "ghost"]}], [open_row(A)])
        self.assertEqual((found[0]["verdict"], found[0]["why"]), ("no", "unknown"))


class SequenceTests(unittest.TestCase):
    def test_accept_then_archive_does_the_first_and_waits_for_the_second(self) -> None:
        words = f"accept {A}, then archive it"
        items = [act(A, "accept"), act(A, "archive")]
        found = run(words, items, [open_row(A)])
        self.assertEqual(verdicts(found), ["do", "wait"])
        self.assertEqual((found[1]["why"], found[1]["calls"]), ("after", []))
        later = run(words, items[1:], [closed_row(A)], offset=1)  # the first step happened
        self.assertEqual((verdicts(later), later[0]["n"], later[0]["cid"]), (["do"], 1, found[1]["cid"]))
        self.assertEqual(later[0]["calls"][0]["body"], {"tasks": [A], "to": "/archive", "remember": False, "step": "act"})
        failed = run(words, items[1:], [open_row(A)], offset=1)  # it did not
        self.assertEqual((verdicts(failed), failed[0]["why"]), (["no"], "state"))

    def test_close_then_archive_and_stop_then_pause(self) -> None:
        self.assertEqual(verdicts(run(f"close {A} and archive it", [act(A, "close"), act(A, "archive")], [open_row(A)])), ["do", "wait"])
        words = f"stop {A} and put it aside"
        items = [act(A, "stop"), act(A, "pause")]
        found = run(words, items, [open_row(A, state="working")])
        self.assertEqual(verdicts(found), ["do", "wait"])
        self.assertEqual(found[0]["calls"], [{"path": "/api/stop", "body": {"task": A}}])
        self.assertEqual(verdicts(run(words, items[1:], [open_row(A)], offset=1)), ["do"])  # the turn stopped: idle now

    def test_pause_then_resume_of_one_task_waits_for_the_pause(self) -> None:
        """A routine of two steps (pause, resume): the resume is not valid while the row says the task runs, so it waits (it was a `no`, and the second step was dropped)."""
        def only(*names: str, **more: Any) -> Dict[str, Any]:
            return row(A, **dict({"actions": [{"action": one, "command": "x"} for one in names], "todo_left": 0}, **more))
        items = [act(A, "pause"), act(A, "resume")]
        found = run("anything", items, [only("pause", "close")])
        self.assertEqual([(one["verdict"], one["why"]) for one in found], [("do", ""), ("wait", "after")])
        later = run("anything", items[1:], [only("resume", "close", paused_since="2026-11-01T00:00:00+00:00")], offset=1)  # the pause happened
        self.assertEqual((verdicts(later), later[0]["cid"]), (["do"], found[1]["cid"]))
        back = run("anything", [act(A, "resume"), act(A, "pause")], [only("resume", "close", paused_since="2026-11-01T00:00:00+00:00")])
        self.assertEqual([(one["verdict"], one["why"]) for one in back], [("do", ""), ("wait", "after")])
        alone = run("anything", [act(A, "resume")], [only("pause", "close")])
        self.assertEqual(verdicts(alone), ["no"])

    def test_a_wait_needs_an_earlier_do_of_the_same_task(self) -> None:
        found = run(f"accept {A}, archive {B}", [act(A, "accept"), act(B, "archive")], [open_row(A), open_row(B)])
        self.assertEqual(verdicts(found), ["do", "no"])
        found = run(f"archive {A}", [act(A, "archive")], [open_row(A)])
        self.assertEqual(verdicts(found), ["no"])

    def test_a_wait_is_not_made_when_the_first_step_is_a_card(self) -> None:
        found = run(f"accept {A}, then archive it", [act(A, "accept"), act(A, "archive")], [open_row(A, why="outbox")])
        self.assertEqual(verdicts(found), ["card", "no"])

    def test_a_wait_needs_the_earlier_step_to_be_a_do(self) -> None:
        found = run(f"accept {A}", [act(A, "accept"), act(A, "archive")], [open_row(A, why="outbox")])  # the accept is a card: nothing to wait for
        self.assertEqual(verdicts(found), ["card", "no"])


    def test_archive_after_accept_in_one_turn_uses_the_wait_rule(self) -> None:
        found = run("anything", [act(A, "accept"), act(A, "archive")], [open_row(A)])
        self.assertEqual([(one["verdict"], one["why"]) for one in found], [("do", ""), ("wait", "after")])


class CallTests(unittest.TestCase):
    def test_the_cid_has_the_boards_form_and_is_stable(self) -> None:
        one = run("pause " + A, [act(A, "pause"), act(A, "pause")], [open_row(A)])
        self.assertTrue(all(re.fullmatch(r"c-[0-9a-f]{16}", entry["cid"]) for entry in one))
        self.assertEqual(one[0]["cid"], "c-" + hashlib.sha256(b"super:turn-1:0").hexdigest()[:16])
        self.assertNotEqual(one[0]["cid"], one[1]["cid"])
        again = run("pause " + A, [act(A, "pause"), act(A, "pause")], [open_row(A)])
        self.assertEqual([x["cid"] for x in one], [x["cid"] for x in again])
        self.assertNotEqual(one[0]["cid"], superexec.decide("ask", "pause " + A, [act(A, "pause")], [open_row(A)], SERVED, "turn-2")[0]["cid"])
        self.assertEqual([x["n"] for x in run("pause " + A, [act(A, "pause")] * 2, [open_row(A)], offset=5)], [5, 6])

    def test_the_calls_equal_table_b_for_each_action_that_can_be_pressed(self) -> None:
        idle = {"bound": True, "state": "idle"}
        cases = [
            ("send", f"tell {A} go", {"kind": "send", "task": A, "text": "go"}, open_row(A, chat=idle), [("/api/super/send", {"task": A, "text": "go"})]),
            ("reopen", f"reopen {A}", {"kind": "reopen", "task": A, "text": "again", "checks": 0}, closed_row(A), [("/api/super/send", {"task": A, "text": "again", "checks": 0, "seen": SAME})]),
            ("steer", f"steer {A}", act(A, "steer", text="use B"), open_row(A, state="working"), [("/api/steer", {"task": A, "text": "use B", "lang": ""})]),
            ("stop", f"stop {A}", act(A, "stop"), open_row(A, state="working"), [("/api/stop", {"task": A})]),
            ("pause", f"pause {A}", act(A, "pause"), open_row(A), [("/api/act", {"action": "pause", "task": A, "step": "act"})]),
            ("resume", f"resume {A}", act(A, "resume"), open_row(A, paused_since="x"), [("/api/act", {"action": "resume", "task": A, "step": "act"})]),
            ("close", f"close {A}", act(A, "close"), open_row(A), [("/api/close", {"task": A, "reason": ""})]),
            ("archive", f"archive {A}", act(A, "archive"), closed_row(A), [("/api/archive", {"tasks": [A], "to": "/archive", "remember": False, "step": "act"})]),
            ("accept", f"accept {A}", act(A, "accept"), open_row(A), [("/api/act", {"action": "accept", "task": A, "step": "act"})]),
            ("autorun off", f"autorun off {A}", act(A, "autorun off"), open_row(A, autorun=True), [("/api/autorun/stop", {"task": A})]),
            ("review set", f"2 more checks for {A}", act(A, "review set", n=2), open_row(A), [("/api/act", {"action": "review set", "task": A, "n": 2, "step": "act"})]),
            ("retry", f"retry {A}", act(A, "retry"), open_row(A, chat={"bound": True, "state": "error", "error": {"message": "x", "resumable": True}}), [("/api/resume", {"task": A})]),
            ("compact", f"compact {A}", act(A, "compact"), open_row(A, chat=idle), [("/api/compact", {"task": A})]),
            ("rename", f"rename {A}", act(A, "rename", title=" Nightly "), open_row(A), [("/api/title", {"task": A, "title": "Nightly"})]),
            ("task link", f"link {A} to ado:123", act(A, "task link", ref="ado:123"), open_row(A), [("/api/act", {"action": "task link", "task": A, "env": "ado:123", "runner": "on", "step": "act"})]),
            ("follow", f"tell me when {A} is done", {"kind": "follow", "task": A, "wait": "done"}, open_row(A), [("super:loop", {"task": A, "wait": "done"})]),  # no board call: `superrun` runs it against the follow-up book
            ("save report", f"save a report of {A}", act(A, "save report"), open_row(A), [("/api/report/save", {"task": A})]),
            ("dismiss action", f"dismiss the call of {A}", act(A, "dismiss action"), open_row(A, **{"super": {"calls": [{"code": "k1"}, {"code": "k2"}]}}),
             [("/api/act", {"action": "dismiss action", "task": A, "step": "act", "code": code, "reason": "", "note": ""}) for code in ("k1", "k2")]),
        ]
        self.assertEqual({case[0] for case in cases}, set(superexec.CAN_PRESS))
        for name, words, item, a_row, expected in cases:
            found = run(words, [item], [a_row])[0]
            self.assertEqual((name, found["verdict"]), (name, "do"))
            self.assertEqual([(call["path"], call["body"]) for call in found["calls"]], expected, name)
            self.assertTrue(all(call["body"].get("task") or call["body"].get("tasks") for call in found["calls"]), name)

    def test_the_tables_agree(self) -> None:
        self.assertTrue(set(superexec.CAN_PRESS).isdisjoint({"approve-plan", "confirm-req", "approve-promote", "approve-action", "recover", "review extend", "review waive", "review dismiss", "autorun on", "task allow", "confirm", "new", "pick"}))

    def test_every_why_a_verdict_gives_is_in_the_table(self) -> None:
        found = run("x", [act(A, "pause")], [open_row(A)]) + run("pause " + A, [{"kind": "pick", "ref": "x", "tasks": [A]}], [open_row(A)]) + run("x", [act(A, "pause")], [open_row(A)], kind="summary")
        self.assertTrue(all(entry["why"] in superexec.WHY for entry in found if entry["verdict"] != "do"))


if __name__ == "__main__":
    unittest.main()
