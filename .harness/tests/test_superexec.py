"""What the board may do itself for one finished super turn (1.9): the five guards, the page's own questions, the group and wait rules, the calls."""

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
    def test_a_task_the_person_did_not_name_is_a_card(self) -> None:
        found = run("pause that one please", [act(A, "pause")], [open_row(A), open_row(B)])
        self.assertEqual((found[0]["verdict"], found[0]["why"]), ("card", "not-named"))
        self.assertEqual(run("pause " + A, [act(A, "pause")], [open_row(A), open_row(B)])[0]["verdict"], "do")

    def test_a_ticket_number_alone_does_not_name_a_task(self) -> None:
        found = run("archive ado:299807", [act(A, "archive")], [closed_row(A)])
        self.assertEqual((found[0]["verdict"], found[0]["why"]), ("card", "not-named"))

    def test_a_button_pick_names_the_task_only_when_its_ref_is_in_the_words(self) -> None:
        picked = {"ref": "the nightly one", "task": A}
        self.assertEqual(run("pause the nightly one", [act(A, "pause")], [open_row(A)], picked=picked)[0]["verdict"], "do")
        self.assertEqual(run("pause the other one", [act(A, "pause")], [open_row(A)], picked=picked)[0]["why"], "not-named")
        self.assertEqual(run("pause the nightly one", [act(B, "pause")], [open_row(A), open_row(B)], picked=picked)[0]["why"], "not-named")

    def test_closed_rows_are_named_for_archive_and_reopen_only(self) -> None:
        self.assertEqual(run("archive " + A, [act(A, "archive")], [closed_row(A)])[0]["verdict"], "do")
        self.assertEqual(run("reopen " + A, [{"kind": "reopen", "task": A, "text": "go on"}], [closed_row(A)])[0]["verdict"], "do")
        self.assertEqual(run("rename " + A, [act(A, "rename", title="x")], [closed_row(A)])[0]["why"], "not-named")

    def test_a_statement_about_a_task_is_not_an_order(self) -> None:
        found = run("how is " + A + "?", [act(A, "archive")], [closed_row(A)])
        self.assertEqual((found[0]["verdict"], found[0]["why"]), ("card", "question"))
        found = run(A + " looks fine", [act(A, "archive")], [closed_row(A)])
        self.assertEqual((found[0]["verdict"], found[0]["why"]), ("card", "no-word"))

    def test_a_question_with_the_action_word_is_a_card(self) -> None:
        for words in ("is " + A + " archived?", "did you archive " + A, A + " archive 了吗", "archive " + A + " now?", "has " + A + " been archived"):
            found = run(words, [act(A, "archive")], [closed_row(A)])
            self.assertEqual((found[0]["verdict"], found[0]["why"]), ("card", "question"), words)

    def test_a_question_or_a_doubt_anywhere_in_the_words_is_a_card(self) -> None:
        for words in (A + " 是不是该归档了", "要不要把 " + A + " 归档", "should we archive " + A, "why not archive " + A, "archive " + A + "? I am not sure", "怎么还没归档 " + A):
            found = run(words, [act(A, "archive")], [closed_row(A)])
            self.assertEqual((found[0]["verdict"], found[0]["why"]), ("card", "question"), words)

    def test_a_polite_order_is_an_order(self) -> None:
        for words in ("can you archive " + A, "could you archive " + A + " please", "please archive " + A, "麻烦把 " + A + " 归档一下"):
            self.assertEqual(run(words, [act(A, "archive")], [closed_row(A)])[0]["verdict"], "do", words)

    def test_a_loose_word_does_not_stand_for_an_action(self) -> None:
        cases = (("check how " + A + " is doing", act(A, "review set", n=2)), ("try " + A + " again later", act(A, "retry")), ("hold on, look at " + A, act(A, "pause")),
                 ("the title of " + A + " is fine", act(A, "rename", title="x")), ("不要动 " + A + " 的别的表", act(A, "dismiss action")))
        for words, item in cases:
            found = run(words, [item], [open_row(A, chat={"bound": True, "state": "error", "resumable": True}, super={"calls": [{"code": "k1"}]})])
            self.assertNotEqual(found[0]["verdict"], "do", words)

    def test_chinese_words_work(self) -> None:
        self.assertEqual(run("把 " + A + " 归档", [act(A, "archive")], [closed_row(A)])[0]["verdict"], "do")
        self.assertEqual(run("暂停 " + A, [act(A, "pause")], [open_row(A)])[0]["verdict"], "do")

    def test_a_turn_that_is_not_an_ask_does_nothing(self) -> None:
        for kind in ("summary", "report", "stop", "other"):
            found = run("pause " + A, [act(A, "pause"), {"kind": "send", "task": A, "text": "x"}], [open_row(A)], kind=kind)
            self.assertEqual(verdicts(found), ["card", "card"], kind)
            self.assertEqual({entry["why"] for entry in found}, {"kind"})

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
    def test_a_named_task_and_a_word_of_the_action_is_a_do_with_the_one_call_open_or_closed(self) -> None:
        for words in (f"save {A} as an HTML report", f"把 {A} 存成报告"):
            for one in (open_row(A), closed_row(A)):
                found = run(words, [act(A, "save report")], [one])[0]
                self.assertEqual((found["verdict"], found["calls"]), ("do", [{"path": "/api/report/save", "body": {"task": A}}]), (words, one["status"]))

    def test_not_named_a_question_or_no_word_is_a_card(self) -> None:
        for words, why in (("save a report of that one", "not-named"), (f"should I save a report of {A}?", "question"), (f"是否要把 {A} 存成报告", "question"), (f"keep {A} safe", "no-word")):
            found = run(words, [act(A, "save report")], [open_row(A), open_row(B)])[0]
            self.assertEqual((found["verdict"], found["why"], found["calls"]), ("card", why, []), words)

    def test_a_summary_turn_presses_nothing(self) -> None:
        self.assertEqual(run(f"report {A}", [act(A, "save report")], [open_row(A)], kind="summary")[0]["why"], "kind")

    def test_with_all_three_or_more_tasks_are_one_card_for_the_group(self) -> None:
        rows = [open_row(A), open_row(B), closed_row(C)]
        found = run("save a report of every task", [act(A, "save report"), act(B, "save report"), act(C, "save report")], rows)
        self.assertEqual([(one["verdict"], one["why"]) for one in found], [("card", "all-group")] * 3)


class AllTests(unittest.TestCase):
    NAMES = (A, B, C, D)

    def test_accept_all_for_four_tasks_is_four_cards_with_one_why(self) -> None:
        found = run("accept all", [act(name, "accept") for name in self.NAMES], [open_row(name) for name in self.NAMES])
        self.assertEqual(verdicts(found), ["card"] * 4)
        self.assertEqual({entry["why"] for entry in found}, {"all-group"})

    def test_pause_all_for_four_idle_tasks_is_four_do(self) -> None:
        found = run("pause all of them", [act(name, "pause") for name in self.NAMES], [open_row(name) for name in self.NAMES])
        self.assertEqual(verdicts(found), ["do"] * 4)
        self.assertEqual([one["calls"][0]["body"]["task"] for one in found], list(self.NAMES))

    def test_chinese_all_and_other_direct_actions(self) -> None:
        rows = [open_row(name, autorun=True) for name in self.NAMES]
        self.assertEqual(verdicts(run("全部 暂停", [act(name, "pause") for name in self.NAMES], rows)), ["do"] * 4)
        self.assertEqual(verdicts(run("turn off autorun everywhere, every task", [act(name, "autorun off") for name in self.NAMES], rows)), ["do"] * 4)

    def test_two_tasks_under_all_may_be_accepted_and_the_group_is_counted_per_action(self) -> None:
        rows = [open_row(name) for name in self.NAMES]
        self.assertEqual(verdicts(run("accept all", [act(A, "accept"), act(B, "accept")], rows)), ["do", "do"])
        found = run("accept and pause all", [act(A, "accept"), act(B, "accept"), act(C, "accept"), act(A, "pause"), act(B, "pause"), act(C, "pause")], rows)
        self.assertEqual(verdicts(found), ["card"] * 3 + ["do"] * 3)

    def test_a_message_to_a_task_named_only_by_all_is_a_card_however_few(self) -> None:
        rows = [open_row(name) for name in self.NAMES]
        send = lambda name: {"kind": "send", "task": name, "text": "write the log"}  # noqa: E731
        found = run("tell all of them to write the log", [send(A), send(B)], rows)
        self.assertEqual([(one["verdict"], one["why"]) for one in found], [("card", "all-group")] * 2)
        found = run("that is all for now; tell " + A + " to write the log", [send(A), send(B)], rows)  # "all" by chance: B was not named
        self.assertEqual([(one["verdict"], one["why"]) for one in found], [("do", ""), ("card", "not-named")])  # since review 2026-11-29: a lone "all" names no task

    def test_tasks_named_one_by_one_are_not_a_group(self) -> None:
        rows = [open_row(name) for name in self.NAMES]
        found = run(f"accept {A}, {B}, {C} and all", [act(A, "accept"), act(B, "accept"), act(C, "accept")], rows)
        self.assertEqual(verdicts(found), ["do"] * 3)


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
        found = self.one("close " + A + " it is done", act(A, "close"), open_row(A))
        self.assertEqual((found["verdict"], found[ "calls"]), ("do", [{"path": "/api/close", "body": {"task": A, "reason": "close " + A + " it is done"}}]))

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

    def test_send_to_a_task_waiting_on_its_own_question_carries_only_the_persons_words(self) -> None:
        words = "tell " + A + " to use the second option"
        item = {"kind": "send", "task": A, "fields": {"goal": "the model's own goal", "scope": "s", "done": "d"}, "text": "the model's text"}
        for why in ("question", "asking", "stopped"):
            found = self.one(words, item, open_row(A, why=why, chat={"bound": True, "state": "idle"}))
            self.assertEqual((found["verdict"], found["calls"][-1]["body"]["text"]), ("do", words), why)
        found = self.one(words, item, open_row(A, chat={"bound": True, "state": "idle"}))
        self.assertEqual(found["calls"][-1]["body"]["text"], "Goal: the model's own goal\nScope: s\nDone when: d")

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

    def test_a_wait_needs_an_earlier_do_of_the_same_task(self) -> None:
        found = run(f"accept {A}, archive {B}", [act(A, "accept"), act(B, "archive")], [open_row(A), open_row(B)])
        self.assertEqual(verdicts(found), ["do", "no"])
        found = run(f"archive {A}", [act(A, "archive")], [open_row(A)])
        self.assertEqual(verdicts(found), ["no"])

    def test_a_wait_is_not_made_when_the_first_step_is_a_card(self) -> None:
        found = run(f"accept {A}, then archive it", [act(A, "accept"), act(A, "archive")], [open_row(A, why="outbox")])
        self.assertEqual(verdicts(found), ["card", "no"])

    def test_a_wait_still_needs_the_guards(self) -> None:
        found = run(f"accept {A}", [act(A, "accept"), act(A, "archive")], [open_row(A)])  # no word for archive
        self.assertEqual(verdicts(found), ["do", "no"])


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
            ("close", f"close {A}", act(A, "close"), open_row(A), [("/api/close", {"task": A, "reason": f"close {A}"})]),
            ("archive", f"archive {A}", act(A, "archive"), closed_row(A), [("/api/archive", {"tasks": [A], "to": "/archive", "remember": False, "step": "act"})]),
            ("accept", f"accept {A}", act(A, "accept"), open_row(A), [("/api/act", {"action": "accept", "task": A, "step": "act"})]),
            ("autorun off", f"autorun off {A}", act(A, "autorun off"), open_row(A, autorun=True), [("/api/autorun/stop", {"task": A})]),
            ("review set", f"2 more checks for {A}", act(A, "review set", n=2), open_row(A), [("/api/act", {"action": "review set", "task": A, "n": 2, "step": "act"})]),
            ("retry", f"retry {A}", act(A, "retry"), open_row(A, chat={"bound": True, "state": "error", "error": {"message": "x", "resumable": True}}), [("/api/resume", {"task": A})]),
            ("compact", f"compact {A}", act(A, "compact"), open_row(A, chat=idle), [("/api/compact", {"task": A})]),
            ("rename", f"rename {A}", act(A, "rename", title=" Nightly "), open_row(A), [("/api/title", {"task": A, "title": "Nightly"})]),
            ("task link", f"link {A} to ado:123", act(A, "task link", ref="ado:123"), open_row(A), [("/api/act", {"action": "task link", "task": A, "env": "ado:123", "runner": "on", "step": "act"})]),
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

    def test_the_words_of_every_state_action_are_in_the_table_and_the_tables_agree(self) -> None:
        self.assertEqual(set(superexec.ACTION_WORDS), set(superexec.NEEDS_WORD))
        self.assertEqual(set(superexec.CAN_PRESS) - set(superexec.NEEDS_WORD), {"send", "steer"})
        self.assertTrue(set(superexec.CAN_PRESS).isdisjoint({"approve-plan", "confirm-req", "approve-promote", "approve-action", "recover", "review extend", "review waive", "review dismiss", "autorun on", "task allow", "confirm", "new", "pick"}))

    def test_every_why_a_verdict_gives_is_in_the_table(self) -> None:
        found = run("x", [act(A, "pause")], [open_row(A)]) + run("pause " + A, [{"kind": "pick", "ref": "x", "tasks": [A]}], [open_row(A)])
        self.assertTrue(all(entry["why"] in superexec.WHY for entry in found))


if __name__ == "__main__":
    unittest.main()


class ReviewD1Tests(unittest.TestCase):
    """The breaker review of delivery 1 (2026-11-29): each case pressed before; now it is a card, and the plain cases still press."""

    def one(self, words, item, rows):
        found = run(words, [item], rows)[0]
        return found["verdict"], found["why"]

    def test_not_to_is_never_pressed(self) -> None:
        cases = ((f"don't archive {A}", "archive"), (f"never stop {A}", "stop"), (f"no need to close {A}", "close"), (f"不要归档 {A}", "archive"), (f"{A} 先不关闭", "close"))
        for words, action in cases:
            row = closed_row(A) if action == "archive" else open_row(A, state="working")
            self.assertEqual(self.one(words, act(A, action), [row])[1], "negated", words)

    def test_an_action_word_that_starts_a_name_names_nothing(self) -> None:
        rows = [open_row(A), open_row("closeout-notes")]
        self.assertEqual(self.one(f"close {A}", act("closeout-notes", "close"), rows), ("card", "not-named"))

    def test_a_lone_all_is_not_every_task(self) -> None:
        rows = [open_row(A, state="working"), open_row(B, state="working")]
        self.assertEqual(self.one(f"tell {A} to run all the tests and stop when it fails", act(B, "stop"), rows)[1], "not-named")
        self.assertEqual(self.one("stop all tasks", act(B, "stop"), rows)[0], "do")

    def test_send_and_steer_need_their_own_word_and_no_question(self) -> None:
        rows = [open_row(A, state="working"), open_row(B)]
        self.assertEqual(self.one(f"how is {A} doing?", {"kind": "action", "task": A, "action": "steer", "text": "x"}, rows)[1], "question")
        self.assertEqual(self.one(f"{B} looks good", {"kind": "send", "task": B, "text": "agent words"}, rows)[1], "no-word")
        self.assertEqual(self.one(f"tell {B} to rerun", {"kind": "send", "task": B, "text": "please rerun"}, rows)[0], "do")
        self.assertEqual(self.one(f"{B}: rerun it", {"kind": "send", "task": B, "text": "please rerun"}, rows)[0], "do")

    def test_what_the_agent_fills_in_must_be_in_the_words(self) -> None:
        rows = [open_row(A)]
        self.assertEqual(self.one(f"show me the links on {A}", act(A, "task link", ref="ado:999"), rows)[1], "param")
        self.assertEqual(self.one(f"review {A}", act(A, "review set", n=5), rows)[1], "param")
        self.assertEqual(self.one(f"rename {A}", act(A, "rename", title="PWNED"), rows)[1], "param")
        self.assertEqual(self.one(f"rename {A} to Nightly load", act(A, "rename", title="Nightly load"), rows)[0], "do")

    def test_actions_pair_with_the_task_of_their_own_part(self) -> None:
        rows = [open_row(A), open_row(B)]
        found = run(f"accept {A}, close {B}", [act(B, "accept"), act(A, "close")], rows)
        self.assertEqual([one["verdict"] for one in found], ["card", "card"])
        self.assertEqual(self.one(f"stop {A}.", act(A, "stop"), [open_row(A, state="working")])[0], "do")

    def test_the_answer_to_a_task_never_names_another_task(self) -> None:
        rows = [open_row(A, waiting_why="question"), open_row(B)]
        self.assertEqual(self.one(f"yes, close {B}, and {A} is fine", {"kind": "send", "task": A, "text": "x"}, rows)[1], "words")


class ReviewD1Round2Tests(unittest.TestCase):
    """The breaker review round 2 (2026-11-29): each of these pressed before; now none does."""

    def verdict(self, words, item, rows):
        return run(words, [item], rows)[0]["verdict"]

    def test_conditions_later_times_exceptions_take_backs_and_reports_are_cards(self) -> None:
        rows = [open_row(A), open_row(B), open_row(C)]
        for words, item in ((f"accept {A} once the tests pass", act(A, "accept")), (f"等测试过了再 accept {A}", act(A, "accept")), (f"if {A} fails, close {B}", act(B, "close")),
                            (f"accept everything except {B}", act(B, "accept")), (f"全部暂停，除了 {B}", act(B, "pause")), (f"pause {A} instead of {B}", act(B, "pause")),
                            (f"pause {A}. Actually, don't.", act(A, "pause")), (f"archive {A}, no wait, keep it", act(A, "archive")), (f"accept {A}. 不要", act(A, "accept")),
                            (f"别接受 {A}", act(A, "accept")), (f"{A} stopped working", act(A, "stop")), (f"{A}'s report is wrong", act(A, "save report")),
                            (f"turn autorun on for {A}", act(A, "autorun off")), (f"暂停 {A}", act(A, "stop")), (f"I might close {A}", act(A, "close"))):
            board = [open_row(A, state="working", autorun=True, actions=[{"action": "accept", "command": ""}]), open_row(B, actions=[{"action": "accept", "command": ""}]), open_row(C)]
            self.assertNotEqual(self.verdict(words, item, board), "do", words)

    def test_a_message_after_a_close_in_the_same_turn_and_a_repeated_item_are_not_pressed(self) -> None:
        rows = [open_row(A, actions=[{"action": "accept", "command": ""}])]
        found = run(f"accept {A}, then tell it thanks", [act(A, "accept"), {"kind": "send", "task": A, "text": "thanks"}], rows)
        self.assertEqual([(one["verdict"], one["why"]) for one in found], [("do", ""), ("card", "after-close")])

    def test_parameters_are_read_in_the_part_that_orders_them(self) -> None:
        rows = [open_row(A), open_row(B)]
        self.assertEqual(self.verdict(f"link {B}, {A} is ado:555", act(B, "task link", ref="ado:555"), rows), "card")
        self.assertEqual(self.verdict(f"link {A} to ado:12345", act(A, "task link", ref="ado:1234"), rows), "card")
        self.assertEqual(self.verdict(f"link {A} to ado:1234", act(A, "task link", ref="ado:1234"), rows), "do")
        self.assertEqual(self.verdict(f"rename {A} to Shiny", act(A, "rename", title="re"), rows), "card")
