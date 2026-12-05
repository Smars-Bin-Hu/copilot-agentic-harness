"""The super agent learns by itself (`modules/task/superlearn.py`, delivery 3): routines counted from the journal, the sentence the person always adds, the daily learn turn, and the use of a routine (trial, then direct)."""

from __future__ import annotations

import json
import time
import unittest
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from unittest import mock

import support  # noqa: F401 - puts the engine on the path
from support import HarnessTestCase

from core import messages

from modules.task import superact, superday, superexec, superhome, superjournal, superlearn, superprompt, superrun, supercontext, supermemory
from test_superbrain import BrainCase
from test_superexec import SERVED, open_row
from test_superrun import MOMENT, TOKEN, FakeBoard, act, text_of

STEPS = ["accept", "save report", "archive"]
OFFICE = "wrap-up"


def at(minutes: float = 0.0, days: float = 2.0) -> datetime:
    return datetime.now(timezone.utc) - timedelta(days=days) + timedelta(minutes=minutes)


def press(root: Any, task: str, action: str, when: datetime, via: str = "did") -> None:
    """One line of the journal: a press of the board that ended `done`, or one of the person (`pressed`; the page calls the report action `report`)."""
    if via == "pressed":
        superjournal.append(root, "pressed", moment=when, by="you", task=task, act={"save report": "report"}.get(action, action), result="done", cid="c-" + uuid.uuid4().hex[:8])
    else:
        superjournal.append(root, "did", moment=when, by="super", task=task, act=action, cid="c-" + uuid.uuid4().hex[:8], state="done")


def habit(root: Any, tasks: int = 3, steps: Optional[List[str]] = None, via: str = "did", gap: float = 1.0, start: int = 0) -> None:
    for number in range(tasks):
        for place, action in enumerate(steps or STEPS):
            press(root, f"job-{start + number}", action, at(number * 60 + place * gap), via)


def make_routine(root: Any, name: str = OFFICE, steps: Optional[List[str]] = None, state: str = "trial", **more: Any) -> None:
    data = {"steps": steps or ["pause", "resume"], "counted": 3, "seq": "r-x", "state": state, "uses": 0, "trial_ok": 0, "misses": 0, "last_used": "", "created": superhome.local_day(), "removed": False}
    data.update(more)
    assert superhome.write_json(root, f"skills/{name}/steps.json", data).ok
    assert superhome.write_text(root, f"skills/{name}/SKILL.md", f"# {name}\n\nPause, then resume.").ok


class HabitTests(HarnessTestCase):
    def ids(self) -> List[str]:
        return [" > ".join(one["steps"]) for one in superlearn.candidates(self.root)]

    def test_the_same_steps_on_three_tasks_are_a_candidate_and_on_two_they_are_not(self) -> None:
        habit(self.root, 2)
        self.assertEqual(self.ids(), [])
        habit(self.root, 1, start=2)
        found = superlearn.candidates(self.root)
        self.assertEqual([(one["steps"], one["tasks"], one["id"]) for one in found], [(STEPS, 3, superlearn.seq_id(STEPS))])

    def test_a_press_of_the_person_and_one_of_the_board_both_count_and_the_page_names_the_report_action_report(self) -> None:
        habit(self.root, 1, via="pressed", start=0)
        habit(self.root, 1, via="did", start=1)
        habit(self.root, 1, via="pressed", start=2)
        self.assertEqual(self.ids(), ["accept > save report > archive"])

    def test_actions_with_text_and_another_action_between_break_the_steps(self) -> None:
        habit(self.root, 3, ["accept", "archive"], start=0)
        self.assertEqual(self.ids(), ["accept > archive"])
        for number in range(3):  # a message to the task between the two: no routine of two steps there
            press(self.root, f"text-{number}", "accept", at(number * 60), "pressed")
            press(self.root, f"text-{number}", "direct", at(number * 60 + 1), "pressed")
            press(self.root, f"text-{number}", "pause", at(number * 60 + 2), "pressed")
        for number in range(3):  # a decision of the person between them
            press(self.root, f"other-{number}", "accept", at(number * 60 + 20), "pressed")
            press(self.root, f"other-{number}", "approve-plan", at(number * 60 + 21), "pressed")
            press(self.root, f"other-{number}", "resume", at(number * 60 + 22), "pressed")
        self.assertEqual(self.ids(), ["accept > archive"])

    def test_the_steps_must_follow_within_ten_minutes_and_be_two_to_five(self) -> None:
        habit(self.root, 3, ["pause", "resume"], gap=11)
        self.assertEqual(self.ids(), [])
        habit(self.root, 3, ["close"], start=10)
        habit(self.root, 3, ["accept", "close", "pause", "resume", "stop", "retry"], start=20)
        self.assertEqual(self.ids(), [])
        habit(self.root, 3, ["accept", "close", "pause", "resume", "stop"], start=30)
        self.assertEqual(self.ids(), ["accept > close > pause > resume > stop"])

    def test_what_is_older_than_thirty_days_is_not_counted(self) -> None:
        for number in range(3):
            for place, action in enumerate(["pause", "resume"]):
                press(self.root, f"old-{number}", action, at(number * 60 + place, days=40))
        self.assertEqual(superlearn.candidates(self.root), [])

    def test_a_routine_in_use_is_no_candidate_and_one_the_person_removed_is_never_counted_again(self) -> None:
        habit(self.root, 3, ["pause", "resume"])
        self.assertEqual(self.ids(), ["pause > resume"])
        make_routine(self.root)
        self.assertEqual(self.ids(), [])
        found = supercontext.learned(self.root, {"op": "delete", "item": f"{OFFICE}/SKILL.md"})
        self.assertTrue(found["ok"], found)
        self.assertIsNone(superlearn.routine(self.root, OFFICE))
        self.assertEqual(self.ids(), [])  # marked: it stays away
        self.assertTrue(superlearn.read_steps(self.root, OFFICE)["removed"])
        back = supercontext.learned(self.root, {"op": "undo", "change": found["change"]})  # the person takes the removal back
        self.assertTrue(back["ok"], back)
        self.assertEqual(superlearn.routine(self.root, OFFICE)["name"], OFFICE)
        self.assertFalse(superlearn.read_steps(self.root, OFFICE)["removed"])

    def test_steps_without_a_skill_file_are_no_routine_and_block_nothing(self) -> None:
        habit(self.root, 3, ["pause", "resume"])
        superhome.write_json(self.root, "skills/x-skill/steps.json", dict(steps=["pause", "resume"], counted=3, seq="r", state="trial", uses=0, trial_ok=0, misses=0, last_used="", created="2026-11-01", removed=False))
        self.assertEqual(self.ids(), ["pause > resume"])  # steps without a SKILL.md: not a routine


class SentenceTests(HarnessTestCase):
    def three(self, kind: str = "dev", text: str = "Reply in English.") -> Optional[Dict[str, Any]]:
        line = None
        for _ in range(3):
            line = superlearn.note_direct(self.root, kind, text) or line
        return line

    def rules(self) -> List[Dict[str, Any]]:
        return supermemory.Work(self.root).entries()

    def test_the_third_time_the_same_sentence_to_tasks_of_a_kind_is_a_rule_with_no_model_call(self) -> None:
        self.assertIsNone(superlearn.note_direct(self.root, "dev", "Reply in English."))
        self.assertIsNone(superlearn.note_direct(self.root, "dev", "reply  in english"))  # no difference in space, case or punctuation
        line = superlearn.note_direct(self.root, "dev", "Reply in English!")
        self.assertEqual((line["kind"], line["from"], line["tidied"], line["learned"]), ("learn", "counted", 1, 0))
        found = self.rules()
        self.assertEqual([(one["tag"], one["text"]) for one in found], [("send:dev", "Reply in English.")])
        self.assertEqual(supermemory.note_parts(found[0]["note"])["from"], "counted")
        self.assertEqual(superlearn.counted_sentences(self.root, "dev"), ["Reply in English."])
        self.assertEqual(superlearn.counted_sentences(self.root, "qa"), [])

    def test_two_times_another_kind_or_a_long_sentence_make_no_rule(self) -> None:
        superlearn.note_direct(self.root, "dev", "Ship it")
        superlearn.note_direct(self.root, "dev", "Ship it")
        superlearn.note_direct(self.root, "qa", "Ship it")
        self.assertEqual(self.rules(), [])
        for _ in range(4):
            self.assertIsNone(superlearn.note_direct(self.root, "dev", "x" * (superlearn.SENTENCE_MAX + 1)))
        self.assertEqual(self.rules(), [])

    def test_the_rule_is_an_ordinary_change_the_person_can_undo_and_it_does_not_come_back(self) -> None:
        line = self.three()
        shown = supercontext.shown_lines(self.root, [line])[0]
        self.assertEqual((shown["state"], shown["undo"]), ("applied", {"op": "undo", "change": line["change"]}))
        self.assertTrue(supercontext.learned(self.root, {"op": "undo", "change": line["change"]})["ok"])
        self.assertEqual(self.rules(), [])
        self.assertEqual(supercontext.shown_lines(self.root, [line])[0]["redo"], {"op": "redo", "change": line["change"]})
        for _ in range(3):
            self.assertIsNone(superlearn.note_direct(self.root, "dev", "Reply in English."))  # already made once: not again
        self.assertEqual(self.rules(), [])

    def test_the_sentence_is_put_into_a_message_to_a_task_of_that_kind_once(self) -> None:
        self.three()
        row = {"kind": "dev"}
        made = superprompt.compose(self.root, row, {"goal": "Fix it"}, "please")
        self.assertEqual(made["text"].count("Reply in English."), 1)
        again = superprompt.compose(self.root, row, {"goal": "Fix it. Reply in English."}, "please")
        self.assertEqual(again["text"].count("Reply in English."), 1)  # the agent put it in itself
        self.assertNotIn("Reply in English.", superprompt.compose(self.root, {"kind": "qa"}, {"goal": "Fix it"}, "please")["text"])


    def test_a_counted_rule_is_counted_as_used_once_for_each_proposal_and_the_list_says_so(self) -> None:
        self.three()
        made = superprompt.compose(self.root, {"kind": "dev"}, {"goal": "Fix it"}, "please")
        self.assertEqual(len(made["used"]), 1)
        item = made["used"][0]
        superlearn.note_rule_used(self.root, made["used"], "t1:0")
        superlearn.note_rule_used(self.root, made["used"], "t1:0")  # the same card drawn again at the next poll
        self.assertEqual(superlearn.uses_of(self.root), {item: 1})
        superlearn.note_rule_used(self.root, made["used"], "t2:0")
        self.assertEqual(superlearn.uses_of(self.root)[item], 2)
        again = superprompt.compose(self.root, {"kind": "dev"}, {"goal": "Fix it. Reply in English."}, "please")
        self.assertEqual(again["used"], [])  # the agent put it in itself: not used
        shown = [one for one in supercontext.learned(self.root, {"op": "list"})["shelves"]["rule"] if one["id"] == item][0]
        self.assertEqual(shown["used"], 2)
        superlearn.note_rule_used(self.root, None, "t3:0")
        superlearn.note_rule_used(self.root, ["R1"], "")
        self.assertEqual(superlearn.uses_of(self.root)[item], 2)


class SendRuleTests(SentenceTests):
    """Fix: a rule tagged `send:<kind>` is added by code whatever made it; a counted rule nobody uses for 60 days is taken away, the person's and the tidy's never."""

    def later(self, days: int = superlearn.UNUSED_DAYS + 1) -> str:
        return (date.fromisoformat(superhome.local_day()) + timedelta(days=days)).isoformat()

    def test_a_rule_the_person_taught_for_a_kind_is_added_like_a_counted_one(self) -> None:
        supermemory.commit(self.root, [{"op": "add", "shelf": "rule", "when": "send:dev", "text": "Give the branch name."}], "said")
        row = {"kind": "dev"}
        made = superprompt.compose(self.root, row, {"goal": "Fix it"}, "please")
        self.assertEqual(made["text"].count("Give the branch name."), 1)
        self.assertEqual(len(made["used"]), 1)
        self.assertEqual(superprompt.compose(self.root, row, {"goal": "Fix it. Give the branch name!"}, "please")["used"], [])  # already in the text
        self.assertNotIn("Give the branch name.", superprompt.compose(self.root, {"kind": "qa"}, {"goal": "Fix it"}, "please")["text"])
        with mock.patch.object(superact, "MAX_SEND", len(made["text"]) - 5):
            self.assertNotIn("Give the branch name.", superprompt.compose(self.root, row, {"goal": "Fix it"}, "please")["text"])  # no room: not added

    def test_a_rule_the_tidy_kept_is_added_too(self) -> None:
        supermemory.commit(self.root, [{"op": "add", "shelf": "rule", "when": "send:dev", "text": "Give the branch name."}], "said")
        self.assertIsNotNone(supermemory.commit(self.root, [{"op": "set", "id": "R1", "text": "Always give the branch name."}], "tidy"))
        self.assertIn("Always give the branch name.", superprompt.compose(self.root, {"kind": "dev"}, {"goal": "Fix it"}, "please")["text"])

    def test_a_counted_rule_unused_for_sixty_days_is_taken_away_with_a_home_line_and_an_undo(self) -> None:
        self.three()
        item = self.rules()[0]["id"]
        superlearn.sweep(self.root, self.later(superlearn.UNUSED_DAYS - 1))
        self.assertEqual(len(self.rules()), 1)  # 59 days: it stays
        superlearn.sweep(self.root, self.later())
        self.assertEqual(self.rules(), [])
        lines = [one for one in superjournal.read(self.root, superhome.local_day())["lines"] if one["kind"] == "home" and one.get("why") == "unused"]
        self.assertEqual(len(lines), 1)
        self.assertEqual((lines[0]["via"], lines[0]["state"]), ("counted", "applied"))
        done = supercontext.learned(self.root, {"op": "undo", "change": lines[0]["change"]})
        self.assertTrue(done["ok"], done)
        self.assertEqual([one["id"] for one in self.rules()], [item])
        superlearn.sweep(self.root, self.later())  # the undo starts the count again
        self.assertEqual([one["id"] for one in self.rules()], [item])

    def test_a_counted_rule_that_was_used_lately_stays(self) -> None:
        self.three()
        made = superprompt.compose(self.root, {"kind": "dev"}, {"goal": "Fix it"}, "please")
        superlearn.note_rule_used(self.root, made["used"], "t1:0")
        self.assertEqual(superlearn.load(self.root)["used_at"][made["used"][0]], superhome.local_day())
        superlearn.sweep(self.root, self.later(superlearn.UNUSED_DAYS - 1))
        self.assertEqual(len(self.rules()), 1)
        self.assertEqual(superlearn.unused_rules(self.root, self.later()), [(made["used"][0], superhome.local_day())])

    def test_rules_of_the_person_and_the_tidy_are_never_taken_away_by_code_only_asked_about(self) -> None:
        supermemory.commit(self.root, [{"op": "add", "shelf": "rule", "when": "send:dev", "text": "Give the branch name."}, {"op": "add", "shelf": "rule", "when": "send:qa", "text": "Name the test run."}], "said")
        supermemory.commit(self.root, [{"op": "set", "id": "R2", "text": "Always name the test run."}], "tidy")
        superlearn.sweep(self.root, self.later(400))
        self.assertEqual(len(self.rules()), 2)
        self.assertEqual({one["item"] for one in supermemory.due_reviews(self.root, self.later(31))}, {"R1", "R2"})  # the 30-day question for both


class LearnCase(BrainCase):
    def setUp(self) -> None:
        super().setUp()
        for target in (supermemory, messages):
            patch = mock.patch.object(target, "language", return_value="en")
            patch.start()
            self.addCleanup(patch.stop)
        self.brain.away = superday.Away(self.root)
        self.brain.away.seen()
        self.calls: List[Any] = []
        self.brain.run = lambda *args: self.calls.append(args) or []

    def learn(self) -> None:
        superlearn.step(self.brain)

    def sent(self) -> int:
        return len(self.link.sent)

    def candidate(self) -> str:
        habit(self.root, 3, ["pause", "resume"])
        return superlearn.seq_id(["pause", "resume"])

    def answer(self, *ops: Any, say: str = "tidied") -> str:
        return "<harness-home>" + json.dumps({"say": say, "ops": list(ops)}) + "</harness-home>"

    def finish(self, text: str) -> None:
        self.link.finish(text)
        self.brain.talk()

    def lines(self) -> List[Dict[str, Any]]:
        return [one for one in self.brain.talk()["lines"] if one["kind"] == "learn"]


class LearnTurnTests(LearnCase):
    def test_with_nothing_to_do_the_model_is_not_called_and_not_asked_again_at_once(self) -> None:
        self.learn()
        self.assertEqual(self.sent(), 0)
        self.assertGreater(self.brain.learn_at, time.time())

    def test_a_routine_to_name_sends_one_turn_with_the_steps_and_every_rule_and_fact_and_no_task_material(self) -> None:
        supermemory.commit(self.root, [{"op": "add", "shelf": "rule", "when": "always", "text": "No tables."}, {"op": "add", "shelf": "fact", "text": "report-cleanup is for the audit."}], "said")
        found = self.candidate()
        self.learn()
        self.assertEqual(self.sent(), 1)
        text = self.link.sent[0]["text"]
        self.assertIn(f"- {found}: pause > resume (done on 3 tasks)", text)
        self.assertIn("No tables.", text)
        self.assertIn("report-cleanup is for the audit.", text)
        self.assertNotIn("task-000", text)  # the board has tasks; none of their names, states or briefs go in
        self.assertNotIn("Open tasks:", text)
        self.assertNotIn("Your home", text)
        self.assertLessEqual(len(text.split(superlearn.REQUEST)[1]), superlearn.MATERIAL + 4)
        self.assertEqual([one for one in self.brain.talk()["messages"] if one.get("kind") == "learn"], [])  # the turn is no part of the conversation

    def test_the_learn_turn_names_the_language_of_the_board(self) -> None:
        self.candidate()
        with mock.patch.object(supermemory, "language", return_value="zh"):
            self.learn()
        text = self.link.sent[0]["text"].split(superlearn.REQUEST)[1]
        self.assertIn("The person's language is Chinese", text)  # real run 2026-11-30: the routine's description came back in English for a Chinese home

    def test_the_material_is_cut_at_three_thousand_characters(self) -> None:
        for number in range(20):
            supermemory.commit(self.root, [{"op": "add", "shelf": "fact", "text": f"fact {number} " + " ".join(f"note{number}x{word}" for word in range(18))}], "said")
        self.candidate()
        self.learn()
        text = self.link.sent[0]["text"].split(superlearn.REQUEST)[1]
        self.assertLessEqual(len(text), superlearn.MATERIAL + 4)
        self.assertIn("more lines not shown", text)

    def test_once_a_day(self) -> None:
        self.candidate()
        self.learn()
        self.assertEqual(self.sent(), 1)
        self.finish("nothing")
        habit(self.root, 3, ["close", "pause"], start=10)
        self.brain.learn_at = 0
        self.learn()
        self.assertEqual(self.sent(), 1)  # same day: no second turn
        self.when = self.when + timedelta(days=1)
        self.brain.learn_at = 0
        self.brain.away.seen()
        self.learn()
        self.assertEqual(self.sent(), 2)

    def test_not_while_the_page_is_not_open_or_the_chat_is_not_idle(self) -> None:
        self.candidate()
        self.brain.away.last = datetime.now(timezone.utc) - timedelta(minutes=10)
        self.learn()
        self.assertEqual(self.sent(), 0)  # the page was seen ten minutes ago
        self.brain.away.seen()
        self.assertTrue(self.brain.ask("hello")["ok"])
        self.finish("hi")
        self.brain.tick()  # carries the ask out (nothing to press); the tidy looks too and finds the chat not idle
        self.assertEqual(self.sent(), 1)  # the ask
        self.brain.learn_at = 0
        self.learn()
        self.assertEqual(self.sent(), 1)  # the chat ended a moment ago: not idle for 2 minutes
        self.assertGreater(self.brain.learn_at, time.time() + 200)  # 1.9.6 (D11): an early return rests 5 minutes, it is not looked at again at every round
        rec = self.brain.load()
        for one in rec["exchanges"]:
            one["end_ts"] -= 600
        self.brain.save(rec)
        self.brain.learn_at = 0
        self.learn()
        self.assertEqual(self.sent(), 2)

    def test_a_page_that_is_not_open_reads_no_file_and_a_chat_that_is_not_ready_rests_five_minutes(self) -> None:
        """1.9.6 (D11): the early returns do not make the thread read `learn.json` at every round."""
        self.candidate()
        self.brain.away.last = datetime.now(timezone.utc) - timedelta(minutes=10)
        with mock.patch.object(superlearn, "load", side_effect=AssertionError("read")):
            self.learn()  # the page was seen ten minutes ago: from memory, nothing read
        self.assertEqual(self.brain.learn_at, 0.0)
        self.brain.away.seen()
        self.link.ready = False
        before = time.time()
        self.learn()
        self.assertEqual(self.sent(), 0)
        self.assertGreaterEqual(self.brain.learn_at, before + superlearn.RETRY_AFTER - 1)
        with mock.patch.object(superlearn, "load", side_effect=AssertionError("read")):
            self.learn()  # rests: no file at the next round
        self.assertFalse(superlearn.wants(self.brain))

    def test_the_persons_queued_words_go_first(self) -> None:
        self.candidate()
        rec = self.brain.load()
        rec["queued"] = [{"id": "q-1", "text": "wait for me", "at": "now"}]
        self.brain.save(rec)
        self.learn()
        self.assertEqual(self.sent(), 0)

    def test_five_changes_of_rules_and_facts_since_the_last_tidy_are_a_reason_too(self) -> None:
        for number in range(4):
            supermemory.commit(self.root, [{"op": "add", "shelf": "rule", "when": "always", "text": f"rule {number}"}], "said")
        self.learn()
        self.assertEqual(self.sent(), 0)
        supermemory.commit(self.root, [{"op": "add", "shelf": "fact", "text": "a fact"}], "said")
        self.brain.learn_at = 0
        self.learn()
        self.assertEqual(self.sent(), 1)
        self.assertIn("rule 3", self.link.sent[0]["text"])
        self.assertNotIn("Routine candidates", self.link.sent[0]["text"])


class LostTurnTests(LearnCase):
    def lose(self) -> None:
        """The turn ends with an error (no answer), a while ago."""
        self.link.finish("", end="error")
        self.brain.talk()
        rec = self.brain.load()
        rec["exchanges"][-1]["end_ts"] = time.time() - 1000
        self.brain.save(rec)

    def test_the_day_is_done_when_the_answer_comes_back_not_when_the_turn_is_sent(self) -> None:
        self.candidate()
        self.learn()
        self.assertEqual(self.sent(), 1)
        self.assertEqual(superlearn.load(self.root)["last"], "")
        self.finish("nothing")
        self.assertEqual(superlearn.load(self.root)["last"], self.when.date().isoformat())
        self.brain.learn_at = 0
        self.learn()
        self.assertEqual(self.sent(), 1)

    def test_a_turn_that_got_no_answer_is_sent_once_more_after_the_wait_and_no_more_than_twice_a_day(self) -> None:
        self.candidate()
        self.learn()
        self.assertEqual(self.sent(), 1)
        self.lose()
        self.brain.learn_at = 0
        self.learn()
        self.assertEqual(self.sent(), 1)  # RETRY_AFTER has not passed since it was sent
        state = superlearn.load(self.root)
        state["tries"]["ts"] = time.time() - superlearn.RETRY_AFTER - 1
        superlearn.save(self.root, state)
        self.brain.learn_at = 0
        self.learn()
        self.assertEqual(self.sent(), 2)
        self.lose()
        state = superlearn.load(self.root)
        state["tries"]["ts"] = time.time() - superlearn.RETRY_AFTER - 1
        superlearn.save(self.root, state)
        self.brain.learn_at = 0
        self.learn()
        self.assertEqual(self.sent(), 2)  # two tries a day
        self.when = self.when + timedelta(days=1)
        self.brain.learn_at = 0
        self.brain.away.seen()
        self.learn()
        self.assertEqual(self.sent(), 3)


class NamingTests(LearnCase):
    def named(self, rid: str, name: str = OFFICE, text: str = "Pause, then resume.", **more: Any) -> str:
        return self.answer(dict({"op": "name", "routine": rid, "name": name, "text": text}, **more), say="named")

    def test_a_name_creates_the_skill_and_the_steps_file_and_a_line_with_its_undo(self) -> None:
        rid = self.candidate()
        self.learn()
        self.finish(self.named(rid))
        found = superlearn.routine(self.root, OFFICE)
        self.assertEqual((found["steps"], found["state"], found["text"], found["counted"]), (["pause", "resume"], "trial", "Pause, then resume.", 3))
        self.assertIn(OFFICE, superhome.read_text(self.root, f"skills/{OFFICE}/SKILL.md").value)
        line = self.lines()[0]
        self.assertEqual((line["from"], line["text"], line["learned"], line["tidied"], line["routines"], line["state"]), ("tidy", "Tidied 0, learned 1 routines.", 1, 0, [OFFICE], "applied"))
        self.assertEqual(line["undo"], {"op": "undo", "change": line["change"]})
        self.assertEqual(self.brain.talk()["routines"], [{"name": OFFICE, "text": "Pause, then resume.", "steps": ["pause", "resume"], "state": "trial", "uses": 0, "last_used": "", "counted": 3, "misses": 0}])
        self.assertEqual(self.calls, [])  # nothing was pressed in the learn turn
        self.assertTrue(supercontext.learned(self.root, {"op": "undo", "change": line["change"]})["ok"])
        self.assertEqual(self.brain.talk()["routines"], [])  # no SKILL.md: not in use
        self.assertEqual(self.lines()[0]["state"], "undone")

    def test_the_agents_words_cannot_change_the_steps_and_a_skill_it_writes_alone_is_no_routine(self) -> None:
        rid = self.candidate()
        self.learn()
        self.finish(self.answer({"op": "name", "routine": rid, "name": OFFICE, "text": "Do it.", "steps": ["close", "close"], "state": "on"},
                                {"op": "set", "id": f"{OFFICE}/SKILL.md", "text": "# wrap-up\n\nsteps: archive"},
                                {"op": "add", "shelf": "skill", "name": "own-skill", "text": "A skill with no steps."}))
        data = superlearn.read_steps(self.root, OFFICE)
        self.assertEqual((data["steps"], data["state"]), (["pause", "resume"], "trial"))
        self.assertIsNone(superlearn.routine(self.root, "own-skill"))
        self.assertEqual(superlearn.routine(self.root, OFFICE)["steps"], ["pause", "resume"])

    def test_the_block_is_checked_like_any_change(self) -> None:
        rid = self.candidate()
        self.learn()
        self.finish(self.answer({"op": "name", "routine": "r-nothere", "name": "a-name", "text": "x"}, {"op": "name", "routine": rid, "name": "send-dev", "text": "x"}, {"op": "name", "routine": rid, "name": "Bad Name", "text": "x"},
                                {"op": "name", "routine": rid, "name": "long-one", "text": "y" * 400}, {"op": "name", "routine": rid, "name": "fine-one", "text": "ok"}, {"op": "name", "routine": rid, "name": "twice", "text": "ok"}))
        record = supermemory.read_change(self.root, "H1")
        self.assertEqual([one["id"] for one in record["ops"]], ["fine-one/SKILL.md"])
        self.assertEqual([one["code"] for one in record["skipped"]], ["routine", "name", "name", "long", "many"])  # the sixth op is over the five a block may hold
        self.assertEqual(self.brain.load()["exchanges"][-1]["home"]["change"], "H1")

    def test_one_candidate_is_named_once(self) -> None:
        rid = self.candidate()
        self.learn()
        self.finish(self.answer({"op": "name", "routine": rid, "name": "first-name", "text": "a"}, {"op": "name", "routine": rid, "name": "second-name", "text": "b"}))
        record = supermemory.read_change(self.root, "H1")
        self.assertEqual(([one["id"] for one in record["ops"]], [one["code"] for one in record["skipped"]]), (["first-name/SKILL.md"], ["dup"]))

    def test_a_merge_is_a_set_and_a_drop_and_the_tidy_counts_them(self) -> None:
        supermemory.commit(self.root, [{"op": "add", "shelf": "rule", "when": "always", "text": "Say it short."}, {"op": "add", "shelf": "rule", "when": "always", "text": "Keep it short."}], "said")
        rid = self.candidate()
        self.learn()
        self.finish(self.answer({"op": "set", "id": "R1", "text": "Keep answers short."}, {"op": "drop", "id": "R2"}, {"op": "name", "routine": rid, "name": OFFICE, "text": "Pause, then resume."}))
        line = self.lines()[0]
        self.assertEqual((line["tidied"], line["learned"], line["text"]), (2, 1, "Tidied 2, learned 1 routines."))
        self.assertEqual([one["text"] for one in supermemory.Work(self.root).entries()], ["Keep answers short."])
        self.assertEqual(supermemory.read_change(self.root, line["change"])["from"], "tidy")

    def test_proposals_in_a_learn_answer_are_never_pressed(self) -> None:
        self.candidate()
        self.learn()
        self.finish("Done.\n<harness-proposals>" + json.dumps([act("task-000", "pause")]) + "</harness-proposals>")
        self.brain.tick()
        self.assertEqual(self.calls, [])

    def test_at_most_ten_routines(self) -> None:
        for number in range(superlearn.MAX_ROUTINES):
            make_routine(self.root, f"routine-{number}", ["pause", "resume"] if number == 0 else ["accept", "archive"])
        rid = superlearn.seq_id(["close", "pause"])
        habit(self.root, 3, ["close", "pause"])
        self.assertEqual(superlearn.candidates(self.root)[0]["id"], rid)
        self.learn()
        self.assertEqual(self.sent(), 0)  # ten are there already: nothing more is offered for a name


class UseCase(HarnessTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.fake = FakeBoard(open_row("a-task"), open_row("b-task"))
        patch = mock.patch.object(superhome, "now", lambda: MOMENT)
        patch.start()
        self.addCleanup(patch.stop)
        self.runner = superrun.Runner(self.root, self.fake.press, self.fake.rows, served=lambda: SERVED, now=lambda: MOMENT, sleep=lambda _s: None, hold=0)
        self.added: List[Dict[str, Any]] = []
        brain = mock.Mock()
        brain.add_lines = lambda lines: self.added.extend(lines)
        self.board = mock.Mock(root=self.root, super_run=self.runner, brain=brain)
        self.board.rows = self.fake.rows
        make_routine(self.root)

    def keys(self) -> List[str]:
        return [call["key"] + ":" + call["body"].get("task", "") for call in self.fake.calls]

    def state(self) -> Dict[str, Any]:
        return superlearn.read_steps(self.root, OFFICE)

    def use(self, task: str = "a-task") -> Dict[str, Any]:
        return superlearn.use(self.board, {"op": "routine", "name": OFFICE, "task": task}, TOKEN)

    def go(self, card: str, task: str = "a-task") -> Dict[str, Any]:
        return superlearn.go(self.board, {"op": "routine-go", "name": OFFICE, "task": task, "card": card}, TOKEN)


class ExpandTests(UseCase):
    def test_a_routine_in_use_is_its_stored_steps_whatever_the_agent_wrote(self) -> None:
        make_routine(self.root, state="on")
        items, used = superlearn.expand(self.root, [{"kind": "routine", "name": OFFICE, "task": "a-task", "steps": ["close"], "action": "archive"}])
        self.assertEqual((items, used), ([{"kind": "action", "task": "a-task", "action": "pause"}, {"kind": "action", "task": "a-task", "action": "resume"}], [OFFICE]))

    def test_a_routine_in_trial_is_one_card_with_the_stored_steps(self) -> None:
        items, used = superlearn.expand(self.root, [{"kind": "routine", "name": OFFICE, "task": "a-task", "steps": ["close", "close"]}])
        self.assertEqual((items, used), ([{"kind": "routine", "name": OFFICE, "task": "a-task", "steps": ["pause", "resume"], "trial": True}], []))
        found = superact.check(items, self.fake.rows()["rows"])
        self.assertEqual([(one["kind"], one["ok"], one["steps"]) for one in found], [("routine", True, ["pause", "resume"])])

    def test_a_routine_that_is_not_there_or_archived_is_not_ok(self) -> None:
        make_routine(self.root, "old-one", state="archived")
        for name in ("nothing", "old-one", "Bad Name"):
            items, _used = superlearn.expand(self.root, [{"kind": "routine", "name": name, "task": "a-task"}])
            self.assertEqual([(one["ok"], one["why"]) for one in superact.check(items, self.fake.rows()["rows"])], [(False, "routine")])
        self.assertEqual([(one["ok"], one["why"]) for one in superact.check([{"kind": "routine", "name": OFFICE, "task": "nobody", "steps": ["pause", "resume"], "trial": True}], self.fake.rows()["rows"])], [(False, "unknown")])
        self.assertEqual([one["ok"] for one in superact.check([{"kind": "routine", "name": OFFICE, "task": "a-task", "steps": ["pause", "resume"]}], self.fake.rows()["rows"])], [False])  # not made by the board

    def test_a_step_that_is_not_a_plain_action_makes_the_file_bad_and_is_never_pressed(self) -> None:
        self.assertTrue(set(superlearn.COUNT_ACTS) <= set(superexec.CAN_PRESS))
        for locked in ("approve-plan", "send", "autorun on", "task allow"):
            make_routine(self.root, state="on", steps=["pause", locked])
            self.assertIsNone(superlearn.routine(self.root, OFFICE))
            items, used = superlearn.expand(self.root, [{"kind": "routine", "name": OFFICE, "task": "a-task"}])
            self.assertEqual(used, [])
            got = self.runner.run("t1", "ask", "", text_of([{"kind": "routine", "name": OFFICE, "task": "a-task"}]), token=TOKEN)
            self.assertEqual(self.fake.calls, [])
            self.assertEqual([one["status"] for one in got], [""])
            self.assertEqual(self.go("k-1")["why"], "routine")


class TrialTests(UseCase):
    def test_the_first_two_uses_are_a_card_and_the_third_runs_the_steps_at_once(self) -> None:
        first = self.use()
        self.assertEqual((first["ok"], first["how"]), (True, "card"))
        card = first["line"]
        self.assertEqual((card["kind"], card["steps"], card["open"], card["go"]["op"]), ("routine", ["pause", "resume"], True, "routine-go"))
        self.assertEqual(self.fake.calls, [])  # a card presses nothing
        done = self.go(card["card"])
        self.assertEqual((done["ok"], done["how"], [one["status"] for one in done["results"]]), (True, "ran", ["done", "done"]))
        self.assertEqual(self.keys(), ["pause:a-task", "resume:a-task"])
        self.assertEqual((self.state()["state"], self.state()["trial_ok"], self.state()["uses"]), ("trial", 1, 1))
        second = self.use("b-task")
        self.assertEqual(second["how"], "card")  # still a card: one pressed so far
        self.go(second["line"]["card"], "b-task")
        self.assertEqual((self.state()["state"], self.state()["uses"]), ("on", 2))
        self.fake.calls.clear()
        third = self.use()
        self.assertEqual((third["how"], [one["status"] for one in third["results"]]), ("ran", ["done", "done"]))
        self.assertEqual(self.keys(), ["pause:a-task", "resume:a-task"])
        self.assertEqual(self.state()["uses"], 3)
        self.assertEqual(len({one["cid"] for one in third["results"]}), 2)  # each step is its own press with its own undo
        self.assertEqual([one["undo"]["can"] for one in third["line"]["did"]], ["undo", "undo"])

    def test_a_card_is_pressed_once_for_the_task_it_was_made_for_and_only_when_the_board_made_it(self) -> None:
        card = self.use()["line"]["card"]
        self.assertEqual(self.go("k-nothing")["why"], "card")
        self.assertEqual(self.go(card, "b-task")["why"], "card")
        self.assertTrue(self.go(card)["ok"])
        self.assertEqual(self.go(card)["why"], "card")
        self.assertEqual(self.use("nobody")["why"], "task")
        self.assertEqual(superlearn.use(self.board, {"op": "routine", "name": "nothing", "task": "a-task"}, TOKEN)["why"], "routine")
        self.assertEqual(self.go("k-1")["ok"], False)

    def test_the_card_for_the_agents_proposal_is_kept_when_the_runner_sees_it_and_pressed_the_same_way(self) -> None:
        got = self.runner.run("t7", "ask", "", text_of([{"kind": "routine", "name": OFFICE, "task": "a-task"}]), token=TOKEN)
        self.assertEqual([(one["kind"], one["verdict"], one["status"]) for one in got], [("routine", "card", "")])
        self.assertEqual(self.fake.calls, [])
        card = got[0]["cid"]
        self.assertEqual(card, superexec.cid_of("t7", 0))
        self.assertTrue(self.go(card)["ok"])
        self.assertEqual(self.keys(), ["pause:a-task", "resume:a-task"])
        self.assertEqual(self.state()["trial_ok"], 1)

    def test_in_use_the_agents_proposal_presses_each_step_as_its_own_item(self) -> None:
        make_routine(self.root, state="on")
        got = self.runner.run("t8", "ask", "", text_of([{"kind": "routine", "name": OFFICE, "task": "b-task"}]), token=TOKEN)
        self.assertEqual([(one["action"], one["status"], one["n"]) for one in got], [("pause", "done", 0), ("resume", "done", 1)])
        self.assertEqual(self.keys(), ["pause:b-task", "resume:b-task"])
        self.assertEqual((self.state()["uses"], self.state()["last_used"]), (1, superhome.local_day()))
        pressed = [one for one in superjournal.read(self.root, superhome.local_day(MOMENT))["lines"] if one["kind"] == "did" and one["state"] == "done"]
        self.assertEqual(len({one["cid"] for one in pressed}), 2)

    def test_a_step_the_board_would_not_press_is_not_pressed_in_a_routine_either(self) -> None:
        make_routine(self.root, state="on", steps=["pause", "resume"])
        self.fake.table = [open_row("a-task", actions=[{"action": "resume", "command": "x"}])]  # the board does not offer `pause` for this task now
        self.use()
        self.assertEqual(self.keys(), ["resume:a-task"])


class AccountsTests(UseCase):
    def test_three_cards_nobody_pressed_in_a_row_archive_the_routine(self) -> None:
        for _ in range(2):
            self.use()
        self.assertEqual((self.state()["misses"], self.state()["state"]), (1, "trial"))  # a new card makes the older one a miss
        self.use()
        self.assertEqual(self.state()["misses"], 2)
        superlearn.sweep(self.root, moment=time.time() + superlearn.CARD_TTL + 10)  # the last card was never pressed either
        self.assertEqual(self.state()["state"], "archived")
        self.assertEqual(self.use()["why"], "archived")
        line = [one for one in superjournal.read(self.root, superhome.local_day())["lines"] if one["kind"] == "home" and one.get("via") == "routine"]
        self.assertEqual([one["ops"] for one in line], [f"archive {OFFICE}"])

    def test_a_pressed_card_gives_the_misses_back(self) -> None:
        self.use()
        self.use()
        self.assertEqual(self.state()["misses"], 1)
        card = [one for one in superlearn.load(self.root)["cards"].items() if one[1]["state"] == "open"][0][0]
        self.go(card)
        self.assertEqual(self.state()["misses"], 0)

    def test_a_routine_not_used_for_sixty_days_is_archived_and_still_listed_for_the_shelf(self) -> None:
        old = (MOMENT - timedelta(days=61)).strftime("%Y-%m-%d")
        make_routine(self.root, state="on", last_used=old)
        found = superlearn.shown(self.root)
        self.assertEqual([(one["name"], one["state"]) for one in found], [(OFFICE, "archived")])
        make_routine(self.root, state="on", last_used=(MOMENT - timedelta(days=59)).strftime("%Y-%m-%d"))
        self.assertEqual(superlearn.shown(self.root)[0]["state"], "on")

    def test_restoring_a_deleted_routine_makes_it_live_again(self) -> None:
        make_routine(self.root)
        found = supercontext.learned(self.root, {"op": "delete", "item": f"{OFFICE}/SKILL.md"})
        self.assertTrue(found["ok"], found)
        self.assertTrue(superlearn.read_steps(self.root, OFFICE)["removed"])
        old = supermemory.archived(self.root, f"{OFFICE}/SKILL.md")
        back = supercontext.learned(self.root, {"op": "restore", "item": f"{OFFICE}/SKILL.md", "version": old[0][1]})
        self.assertTrue(back["ok"], back)
        self.assertFalse(superlearn.read_steps(self.root, OFFICE)["removed"])
        self.assertEqual(superlearn.routine(self.root, OFFICE)["name"], OFFICE)

    def test_the_list_op_carries_the_routines(self) -> None:
        self.assertEqual([one["name"] for one in supercontext.learned(self.root, {"op": "list"})["routines"]], [OFFICE])
        self.assertEqual(supercontext.learned(self.root, {"op": "routine"})["why"], "op")

    def test_the_list_op_carries_the_uses_of_a_routine_on_its_skill_item(self) -> None:
        make_routine(self.root, state="on", uses=4)
        listed = supercontext.learned(self.root, {"op": "list"})
        skill = [one for one in listed["shelves"]["skill"] if one["id"] == f"{OFFICE}/SKILL.md"][0]
        self.assertEqual(skill["used"], 4)
        self.assertEqual([(one["name"], one["uses"]) for one in listed["routines"]], [(OFFICE, 4)])


if __name__ == "__main__":
    unittest.main()


class BreakerFixTests(HarnessTestCase):
    """Breaker review of deliveries 2 and 3 (2026-11-30): five ways the home or the habits could grow without the person."""

    @staticmethod
    def block(*ops: Dict[str, Any]) -> str:
        return "ok <harness-home>" + json.dumps({"say": "x", "ops": list(ops)}) + "</harness-home>"

    def test_a_removed_routine_does_not_come_back_when_the_agent_writes_its_skill_again(self) -> None:
        make_routine(self.root, removed=True)
        self.assertTrue(superhome.write_text(self.root, f"skills/{OFFICE}/SKILL.md", f"# {OFFICE}\n\nrevived").ok)
        self.assertIsNone(superlearn.routine(self.root, OFFICE))
        self.assertEqual([one["name"] for one in superlearn.routines(self.root) if one.get("state") != "archived"], [])

    def test_a_learn_turn_may_only_set_drop_and_name(self) -> None:
        day = superhome.local_day()
        supermemory.apply(self.root, "ask", "t1", "w", self.block({"op": "add", "shelf": "rule", "when": "always", "text": "Short answers."}), day)
        found = supermemory.apply(self.root, "learn", "t2", "", self.block({"op": "add", "shelf": "rule", "when": "always", "text": "Always press accept."},
                                                                         {"op": "set", "id": "R1", "when": "always", "text": "Very short answers."}), day)
        self.assertEqual(found["counts"], {"set": 1, "add": 0, "drop": 0})
        self.assertEqual([one["code"] for one in found["skipped"]], ["op"])
        rules = superhome.read_text(self.root, "INSTRUCTIONS.md").value
        self.assertNotIn("Always press accept", rules)

    def test_keep_moves_only_the_review_date_of_the_code_comment(self) -> None:
        day = superhome.local_day()
        supermemory.apply(self.root, "ask", "t1", "w", self.block({"op": "add", "shelf": "rule", "when": "report", "text": "Schedule a review 2026-01-05 for every report."}), day)
        before = superhome.read_text(self.root, "INSTRUCTIONS.md").value
        self.assertTrue(supermemory.keep(self.root, "R1", day)["ok"])
        after = superhome.read_text(self.root, "INSTRUCTIONS.md").value
        self.assertIn("Schedule a review 2026-01-05 for every report.", after)  # the rule's own words are untouched
        self.assertNotEqual(before.split("\n")[1], after.split("\n")[1])  # the comment line's date moved

    def test_presses_the_person_took_back_are_no_habit(self) -> None:
        habit(self.root, 3)
        for line in [one for day in superjournal.days(self.root) for one in superjournal.read(self.root, day)["lines"] if one.get("kind") == "did"]:
            superjournal.append(self.root, "did", by="person", task=line["task"], act="reopen", cid="c-" + uuid.uuid4().hex[:8], state="done", undo_of=line["cid"])
        self.assertEqual(superlearn.candidates(self.root), [])

    def test_only_typed_direct_words_are_counted_and_a_far_follow_time_is_refused(self) -> None:
        from pathlib import Path
        from modules.task import superloops
        web = Path(superlearn.__file__).resolve().parent
        self.assertIn('typed: true', (web / "web" / "superdirect.js").read_text(encoding="utf-8"))
        self.assertIn('data.get("typed") is True', (web / "boardserve.py").read_text(encoding="utf-8"))
        self.assertIsNone(superloops.parse_at("9999-12-31T23:59:59", datetime.now(timezone.utc)))
