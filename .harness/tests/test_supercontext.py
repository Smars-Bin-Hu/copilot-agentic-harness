"""What the super agent's chat is given about its home, and when (`supercontext`, `supernames`; super agent rework, delivery 2, step 17): a new chat after a long idle, the stable block once and again when it changed,
a file edited outside the board, the names the person uses, a task that is gone, the review of a rule or a fact."""

from __future__ import annotations

import json
import time
import unittest
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest import mock

import support  # noqa: F401 - puts the engine on the path
from modules.task import superbrain, supercontext, superspare, superhome, superloops, supermemory, supernames
from support import HarnessTestCase
from test_boardserve import ServeCase
from test_superbrain import BrainCase, many
from test_superview import result, row

HOME = ".workspace/super"


def block(*ops: Any, say: str = "ok") -> str:
    return "<harness-home>" + json.dumps({"say": say, "ops": list(ops)}, ensure_ascii=False) + "</harness-home>"


def rule(text: str, when: str = "always") -> Dict[str, Any]:
    return {"op": "add", "shelf": "rule", "when": when, "text": text}


class ContextCase(BrainCase):
    def setUp(self) -> None:
        super().setUp()
        patch = mock.patch.object(supermemory, "language", return_value="en")
        patch.start()
        self.addCleanup(patch.stop)
        self.n = 0

    def reply(self, text: str = "ok", credits: float = 0.24) -> None:
        self.link.finish(text, credits)
        self.brain.talk()

    def say(self, words: Optional[str] = None, answer: str = "ok", **more: Any) -> Dict[str, Any]:
        self.n += 1
        got = self.brain.ask(words or f"word {self.n}", **more)
        self.assertTrue(got.get("ok"), got)
        self.reply(answer)
        return got

    def age(self, seconds: float = 400) -> None:
        rec = self.brain.load()
        rec["exchanges"][-1]["end_ts"] -= seconds
        self.brain.save(rec)

    def hold(self, tokens: int) -> None:
        """The chat holds `tokens` now: the usage of its newest turn says so."""
        self.link.state["turns"][-1]["usage"].update(inputTokens=tokens - 100, outputTokens=100)

    def sent(self) -> str:
        return self.link.sent[-1]["text"]

    def path(self, rel: str) -> Path:
        return self.root / HOME / rel

    def read(self, rel: str) -> str:
        target = self.path(rel)
        return target.read_text(encoding="utf-8") if target.is_file() else ""

    def lines(self, kind: str = "") -> List[Dict[str, Any]]:
        return [one for one in self.brain.talk()["lines"] if not kind or one["kind"] == kind]


class NewChatTests(ContextCase):
    """1.9.20: the chat is left by its size and its cache (`superspare`), not after 20 turns and 5 idle minutes."""

    def test_a_large_chat_whose_cache_went_cold_starts_a_new_one_and_not_before(self) -> None:
        for _ in range(25):
            self.say()
        self.age()
        self.say()  # many turns and long idle, but small (no size is known, then 30,000): not left
        self.hold(30000)
        self.age()
        self.say()
        self.assertEqual(self.link.made, 1)
        self.hold(71000)
        self.say()  # over the line, but the last turn ended a moment ago: the cache is warm
        self.assertEqual(self.link.made, 1)
        self.hold(70000)
        self.age()
        self.say()  # exactly the line: not more
        self.assertEqual(self.link.made, 1)
        self.hold(71000)
        self.age(200)  # the cache of the model lives 300 s, less the margin of 30
        self.say()
        self.assertEqual(self.link.made, 1)
        self.hold(71000)
        self.age()
        self.say("a new start")
        self.assertEqual(self.link.made, 2)
        self.assertNotEqual(self.link.sent[-1]["plan"]["chat"], self.link.sent[-2]["plan"]["chat"])
        self.age()
        self.say()
        self.assertEqual(self.link.made, 2)  # the new chat is small: it goes on
        self.assertEqual(self.brain.talk()["messages"][-1]["role"], "agent")
        self.assertGreater(self.brain.talk()["spent"], 0)  # what the old chat spent stays counted

    def test_the_first_turn_of_the_new_chat_has_the_last_eight_exchanges_and_the_stable_block(self) -> None:
        self.say("teach me", block(rule("Errors first.")) + "\nNoted.")
        for index in range(12):
            self.say(f"talk {index}", f"answer {index} " + "y" * 900)
        self.assertNotIn("The last 8 exchanges", self.sent())
        self.hold(90000)
        self.age()
        self.say("again")
        text = self.sent()
        self.assertIn("The last 8 exchanges of the chat before this one:", text)
        self.assertIn("Person: talk 11", text)
        self.assertIn("Person: talk 4", text)
        self.assertNotIn("Person: talk 3", text)
        self.assertIn("You: answer 11 ", text)
        self.assertLess(len(text), 10000)  # the answers are cut
        self.assertIn("[R1]", text)  # the stable block goes again in a new chat
        self.assertLess(text.index("Your home"), text.index("The last 8 exchanges"))
        self.say("and on")
        self.assertNotIn("The last 8 exchanges", self.sent())
        self.assertNotIn("[R1]", self.sent())

    def test_a_new_day_starts_with_the_words_of_the_day_before(self) -> None:
        self.say("yesterday words", "yesterday answer")
        self.when = datetime(2026, 11, 18, 9, 30)
        self.say("today")
        self.assertIn("Person: yesterday words", self.link.sent[1]["text"])
        self.assertIn("You: yesterday answer", self.link.sent[1]["text"])

    def test_numbers_are_constants(self) -> None:
        self.assertEqual(supercontext.RECENT, 8)
        self.assertEqual(superspare.lines(self.root, superbrain.MODEL_ID), {"new": 70000.0, "compact": 80000.0})
        self.assertFalse(hasattr(supercontext, "new_chat_due"))  # the rule of 20 turns and 5 idle minutes is gone


class StableBlockTests(ContextCase):
    def test_the_block_goes_once_at_the_start_of_a_chat_and_again_only_when_it_changed(self) -> None:
        self.say("one")
        self.assertNotIn("Your home", self.sent())  # an empty home says nothing
        self.say("two", block(rule("Errors first.", "report"), {"op": "add", "shelf": "fact", "text": "A is for the audit."}))
        self.say("three")
        self.assertIn("[R1] 〔when reporting〕Errors first.", self.sent())  # the answer changed the home: the block goes once
        self.assertIn("- [fact-0001] A is for the audit.", self.sent())
        self.assertNotIn("<!--", self.sent())
        self.say("four")
        self.assertNotIn("Your home", self.sent())
        self.say("five")
        self.assertNotIn("Your home", self.sent())
        self.assertTrue(self.sent().endswith("Person asks: five"))
        self.assertEqual(self.brain.load()["stable"]["fp"], supercontext.fingerprint(self.sent_block()))

    def sent_block(self) -> str:
        return supercontext.stable_text(self.root, set(), set(), set())

    def test_a_chat_that_is_new_carries_it_whatever_the_kind_of_turn(self) -> None:
        self.say("teach", block(rule("Errors first.", "report")))
        self.say("x")
        self.assertTrue(self.brain.summary()["ok"])
        self.assertNotIn("Your home", self.sent())  # the chat was told already
        self.reply("Summary.")
        self.say()
        self.hold(90000)
        self.age()
        self.assertTrue(self.brain.summary()["ok"])
        self.assertIn("[R1]", self.sent())  # a summary opening a new chat carries it, so does a report

    def test_a_home_that_became_empty_says_so_once(self) -> None:
        self.say("teach", block(rule("Errors first.")))
        self.say("x")
        self.assertIn("[R1]", self.sent())
        self.say("y", block({"op": "drop", "id": "R1"}))
        self.say("z")
        self.assertIn(supercontext.EMPTY_NOW, self.sent())
        self.say("again")
        self.assertNotIn(supercontext.EMPTY_NOW, self.sent())

    def test_the_names_of_the_skills_in_the_home_are_in_the_block(self) -> None:
        self.say("teach", block({"op": "add", "shelf": "skill", "name": "weekly", "text": "Weekly\nSay what changed."}))
        self.say("x")
        self.assertIn("Skills in your home: weekly", self.sent())


class LoopsInBlockTests(HarnessTestCase):
    """The open loops are the tail of the stable block (a new chat of a new day is told them); the fingerprint does not move with them."""

    def make(self, *tasks: str) -> None:
        loops = superloops.Loops(self.root)
        for task in tasks:
            self.assertTrue(loops.open_follow(task, "done")["ok"])

    def block(self) -> str:
        return supercontext.stable_text(self.root, set(), set(), set())

    def test_one_line_for_each_open_loop_and_nothing_when_there_is_none(self) -> None:
        self.assertEqual(self.block(), "")
        self.make("job-a", "job-b")
        text = self.block()
        self.assertIn("Open follow-ups", text)
        self.assertEqual(len([one for one in text.split("\n") if one.startswith("- job-")]), 2)
        self.assertIn("- job-a: waits for it to finish, since ", text)

    def test_at_most_five_lines_and_the_block_keeps_its_size_limit(self) -> None:
        self.make(*[f"job-{n}" for n in range(8)])
        text = self.block()
        self.assertEqual(len([one for one in text.split("\n") if one.startswith("- ")]), supercontext.LOOPS_LINES + 1)
        self.assertIn("- (+3 more)", text)
        supermemory.commit(self.root, [rule("Long rule. " + "x" * 150) for _ in range(5)], "said", day="2026-11-30")
        for number in range(30):
            supermemory.commit(self.root, [{"op": "add", "shelf": "fact", "text": f"Fact {number} " + "y" * 150}], "said", day="2026-11-30")
        full = self.block()
        self.assertLessEqual(len(full), supercontext.STABLE_CHARS)
        self.assertIn("- job-0: waits", full)  # the loops are cut last: the rest gives room

    def test_the_fingerprint_does_not_move_when_a_loop_opens_or_closes(self) -> None:
        supermemory.commit(self.root, [rule("Errors first.")], "said", day="2026-11-30")
        before = supercontext.fingerprint(self.block())
        self.make("job-a")
        self.assertIn("Open follow-ups", self.block())
        self.assertEqual(supercontext.fingerprint(self.block()), before)  # a chat that goes on is not told its home at each send
        self.assertEqual(supercontext.due_text(self.block(), before, False), "")
        self.assertIn("job-a", supercontext.due_text(self.block(), before, True))  # a new chat gets the block whole, loops too


class RemovedNameTests(HarnessTestCase):
    """A name the person removed is never counted again (`supernames.unname`)."""

    def test_two_more_presses_do_not_bring_a_removed_name_back(self) -> None:
        superhome.prepare(self.root)
        open_tasks = {"job-a", "job-b"}
        supernames.pick(self.root, "the login one", "job-a", open_tasks)
        self.assertEqual(supernames.pick(self.root, "the login one", "job-a", open_tasks), {"ref": "the login one", "task": "job-a"})
        self.assertTrue(supernames.unname(self.root, "the login one")["ok"])
        for _ in range(4):
            self.assertIsNone(supernames.pick(self.root, "the login one", "job-a", open_tasks))
        self.assertEqual(supernames.read(self.root)["names"], {})
        self.assertNotIn("removed", json.dumps(supernames.shown(self.root)))  # the agent never sees the list
        self.assertNotIn("the login one", (self.root / HOME / "memory" / "names.json").read_text(encoding="utf-8") if (self.root / HOME / "memory" / "names.json").exists() else "")

    def test_only_that_ref_and_task_pair_is_blocked(self) -> None:
        superhome.prepare(self.root)
        open_tasks = {"job-a", "job-b"}
        supernames.pick(self.root, "the login one", "job-a", open_tasks)
        supernames.pick(self.root, "the login one", "job-a", open_tasks)
        supernames.unname(self.root, "the login one")
        supernames.pick(self.root, "the login one", "job-b", open_tasks)
        self.assertEqual(supernames.pick(self.root, "the login one", "job-b", open_tasks), {"ref": "the login one", "task": "job-b"})  # the same words for another task
        supernames.pick(self.root, "other", "job-a", open_tasks)
        self.assertEqual(supernames.pick(self.root, "other", "job-a", open_tasks), {"ref": "other", "task": "job-a"})


class HandEditTests(ContextCase):
    def teach(self) -> str:
        self.say("teach", block(rule("Errors first.", "report")))
        original = self.read("INSTRUCTIONS.md")
        self.assertEqual(self.lines(), [])  # what the board wrote itself is not an outside edit
        return original

    def test_an_edit_outside_gives_one_line_with_the_restore_and_the_block_goes_again_once(self) -> None:
        original = self.teach()
        self.path("INSTRUCTIONS.md").write_text(original.replace("Errors first.", "Errors last."), encoding="utf-8")
        self.say("after the edit")
        found = self.lines("edit")
        self.assertEqual(len(found), 1)
        one = found[0]
        self.assertEqual((one["file"], one["what"], one["can"], one["acts"], one["restore"]), ("INSTRUCTIONS.md", "changed", True, False, {"op": "restore-written", "file": "INSTRUCTIONS.md"}))
        self.assertIn("INSTRUCTIONS.md", one["text"])
        self.assertIn("Errors last.", self.sent())  # the block carries what the file says now
        self.say("again")
        self.assertEqual(len(self.lines("edit")), 1)  # taken as known: not said twice
        self.assertNotIn("Your home", self.sent())
        done = supercontext.learned(self.root, one["restore"])
        self.assertTrue(done["ok"], done)
        self.assertEqual(self.read("INSTRUCTIONS.md"), original)
        self.assertFalse(self.lines("edit")[0]["can"])  # nothing left to restore
        self.assertIsNone(self.lines("edit")[0]["restore"])
        self.say("after the restore")
        self.assertIn("Errors first.", self.sent())  # the block changed back: once
        self.assertEqual(len(self.lines("edit")), 1)
        self.assertEqual(supercontext.learned(self.root, {"op": "restore-written", "file": "INSTRUCTIONS.md"})["why"], "same")

    def test_a_removed_file_is_given_back_and_a_new_one_has_no_restore(self) -> None:
        self.say("teach", block({"op": "add", "shelf": "fact", "text": "A is for the audit."}))
        fact = self.path("memory/fact-0001.md")
        text = fact.read_text(encoding="utf-8")
        fact.unlink()
        self.path("memory/fact-0002.md").write_text("---\nid: fact-0002\nfrom: hand\nreview: 2027-01-01\n---\nmine\n", encoding="utf-8")
        self.say("x")
        by_file = {one["file"]: one for one in self.lines("edit")}
        self.assertEqual((by_file["memory/fact-0001.md"]["what"], by_file["memory/fact-0001.md"]["can"]), ("gone", True))
        self.assertEqual((by_file["memory/fact-0002.md"]["what"], by_file["memory/fact-0002.md"]["can"]), ("new", False))
        self.assertTrue(supercontext.learned(self.root, {"op": "restore-written", "file": "memory/fact-0001.md"})["ok"])
        self.assertEqual(fact.read_text(encoding="utf-8"), text)
        self.assertIn("fact-0001", self.read("MEMORY.md"))  # the index follows
        self.assertEqual(supercontext.learned(self.root, {"op": "restore-written", "file": "memory/fact-0002.md"})["why"], "version")
        for bad in ("memory/names.json", "../x", "loops.json", None, 4):
            self.assertFalse(supercontext.learned(self.root, {"op": "restore-written", "file": bad})["ok"], bad)

    def test_a_file_the_code_owns_is_not_in_the_edit_lines_except_the_ones_the_board_acts_on(self) -> None:
        self.teach()
        self.path("loops.json").write_text("{}", encoding="utf-8")
        self.say("x")
        self.assertEqual(self.lines("edit"), [])

    def test_a_home_copied_in_is_taken_as_it_is_with_one_line_and_its_names_are_not_used(self) -> None:
        (self.path("memory")).mkdir(parents=True)
        self.path("INSTRUCTIONS.md").write_text("- [R1] 〔always〕Copied rule.\n  <!-- said · 2026-11-01 t1 · H1 · review 2027-01-01 -->\n", encoding="utf-8")
        self.path("memory/names.json").write_text(json.dumps({"login one": {"task": self.rows["rows"][1]["task"], "picked": 2, "since": "2026-11-01"}}), encoding="utf-8")
        self.say("x")
        found = self.lines("edit")
        self.assertEqual([(one["what"], one["acts"]) for one in found], [("adopted", True)])
        self.assertEqual(found[0]["trust"], {"op": "trust-names"})
        self.assertIn("Copied rule.", self.sent())  # the free zone is taken as it is
        self.assertNotIn("login one", self.sent())  # the names are not
        self.say("again")
        self.assertEqual(len(self.lines("edit")), 1)
        self.assertTrue(supercontext.learned(self.root, {"op": "trust-names"})["ok"])
        self.assertIsNone(self.lines("edit")[0]["trust"])
        self.say("with the names")
        self.assertIn("'login one' = " + self.rows["rows"][1]["task"], self.sent())

    def test_a_names_file_edited_by_hand_is_not_trusted_until_the_person_says_so(self) -> None:
        name = self.rows["rows"][1]["task"]
        self.say("the login one")
        self.pick("the login one", name)
        self.pick("the login one", name)
        self.assertEqual(supernames.shown(self.root), {"the login one": name})
        data = json.loads(self.read("memory/names.json"))
        data["other"] = {"task": name, "picked": 2, "since": "now"}
        self.path("memory/names.json").write_text(json.dumps(data), encoding="utf-8")
        self.say("x")
        self.assertEqual([(one["file"], one["acts"], one["trust"]) for one in self.lines("edit")], [("memory/names.json", True, {"op": "trust-names"})])
        self.assertEqual(supernames.shown(self.root), {})
        self.assertNotIn("Names the person uses", self.sent())
        supercontext.learned(self.root, {"op": "trust-names"})
        self.assertEqual(set(supernames.shown(self.root)), {"the login one", "other"})

    def pick(self, ref: str, task: str) -> None:
        self.say(ref, picked={"ref": ref, "task": task})


class NamesTests(ContextCase):
    def pick(self, ref: str, task: str) -> None:
        self.say(ref, picked={"ref": ref, "task": task})

    def tasks(self) -> List[str]:
        return [one["task"] for one in self.rows["rows"]]

    def test_two_presses_of_the_same_candidate_note_a_name_with_one_line_and_the_block_shows_it(self) -> None:
        name = self.tasks()[1]
        self.say("the login one")  # the words the person typed first
        self.pick("the login one", name)
        self.assertEqual(self.lines("name"), [])  # one press is not a name
        self.assertEqual(supernames.read(self.root)["names"], {})
        self.pick("the login one", name)
        found = self.lines("name")
        self.assertEqual(len(found), 1)
        self.assertEqual((found[0]["ref"], found[0]["task"], found[0]["live"], found[0]["undo"]), ("the login one", name, True, {"op": "unname", "ref": "the login one"}))
        self.assertIn(name, found[0]["text"])
        self.assertIn("the login one", found[0]["text"])
        names = json.loads(self.read("memory/names.json"))
        self.assertEqual(set(names["the login one"]), {"task", "picked", "since"})
        self.assertEqual((names["the login one"]["task"], names["the login one"]["picked"]), (name, 2))
        self.say("next")
        self.assertIn(f"Names the person uses: 'the login one' = {name}", self.sent())
        self.say("again")
        self.assertNotIn("Names the person uses", self.sent())  # told once
        self.assertEqual(self.lines("edit"), [])  # what code wrote is not an outside edit
        journal = (self.root / HOME / "journal").glob("*.jsonl").__next__().read_text(encoding="utf-8")
        self.assertIn("name 'the login one'", journal)

    def test_the_list_op_carries_the_names_the_day_the_home_was_made_and_whether_the_file_is_trusted(self) -> None:
        name = self.tasks()[1]
        self.say("the login one")
        self.pick("the login one", name)
        self.pick("the login one", name)
        listed = supercontext.learned(self.root, {"op": "list"})
        self.assertEqual([(one["ref"], one["task"], one["picked"]) for one in listed["names"]], [("the login one", name, 2)])
        self.assertEqual((listed["names_trusted"], listed["since"]), (True, superhome.status(self.root)["born"]))
        self.assertRegex(listed["since"], r"^\d{4}-\d{2}-\d{2}$")
        target = self.root / HOME / "memory" / "names.json"
        target.write_text(target.read_text(encoding="utf-8") + "\n", encoding="utf-8")  # an outside edit: shown, but not trusted
        again = supercontext.learned(self.root, {"op": "list"})
        self.assertEqual((len(again["names"]), again["names_trusted"]), (1, False))
        self.assertTrue(supercontext.learned(self.root, {"op": "trust-names"})["ok"])
        self.assertTrue(supercontext.learned(self.root, {"op": "list"})["names_trusted"])
        self.assertTrue(supercontext.learned(self.root, {"op": "unname", "ref": "the login one"})["ok"])
        self.assertEqual(supercontext.learned(self.root, {"op": "list"})["names"], [])

    def test_a_press_with_words_the_person_did_not_type_before_counts_nothing(self) -> None:
        name = self.tasks()[1]
        self.say("fresh words", picked={"ref": "fresh words", "task": name})  # the words are new: the press is dropped
        self.pick("fresh words", name)  # counts one
        self.assertEqual(supernames.read(self.root)["names"], {})
        self.pick("fresh words", name)
        self.assertEqual(set(supernames.read(self.root)["names"]), {"fresh words"})

    def test_the_undo_removes_the_name(self) -> None:
        name = self.tasks()[1]
        self.say("the login one")
        self.pick("the login one", name)
        self.pick("the login one", name)
        done = supercontext.learned(self.root, {"op": "unname", "ref": "the login one"})
        self.assertTrue(done["ok"], done)
        self.assertEqual(supernames.read(self.root)["names"], {})
        self.assertFalse(self.lines("name")[0]["live"])
        self.assertIsNone(self.lines("name")[0]["undo"])
        self.assertEqual(supercontext.learned(self.root, {"op": "unname", "ref": "the login one"})["why"], "gone")
        self.say("next")
        self.assertNotIn("the login one", self.sent())

    def test_a_ref_pressed_for_two_tasks_is_not_recorded(self) -> None:
        first, second = self.tasks()[1], self.tasks()[2]
        self.say("the login one")
        self.pick("the login one", first)
        self.pick("the login one", second)
        self.pick("the login one", first)
        self.pick("the login one", first)
        self.assertEqual(supernames.read(self.root)["names"], {})
        self.assertEqual(self.lines("name"), [])

    def test_a_task_that_closes_or_goes_takes_its_names_with_it(self) -> None:
        name, other = self.tasks()[1], self.tasks()[2]
        self.say("a")
        self.pick("a", name)
        self.pick("a", name)
        self.say("b")
        self.pick("b", other)
        self.pick("b", other)
        self.assertEqual(set(supernames.read(self.root)["names"]), {"a", "b"})
        self.rows["rows"][1]["status"] = "closed"
        del self.rows["rows"][2]  # archived: the board does not list it
        self.say("go on")
        self.assertEqual(supernames.read(self.root)["names"], {})
        self.assertNotIn("Names the person uses", self.sent())
        journal = (self.root / HOME / "journal").glob("*.jsonl").__next__().read_text(encoding="utf-8")
        self.assertIn("name 'a' removed", journal)
        self.assertIn("name 'b' removed", journal)
        self.assertEqual(self.lines("name")[0]["live"], False)

    def test_only_a_hundred_names_and_a_press_for_a_task_that_is_not_open_counts_nothing(self) -> None:
        name = self.tasks()[1]
        with mock.patch.object(supernames, "MAX_NAMES", 1):
            self.say("a")
            self.pick("a", name)
            self.pick("a", name)
            self.say("b")
            self.pick("b", name)
            self.pick("b", name)
        self.assertEqual(set(supernames.read(self.root)["names"]), {"a"})
        self.assertEqual(supernames.MAX_NAMES, 100)
        self.say("c")
        self.pick("c", "no-such-task")
        self.pick("c", "no-such-task")
        self.assertNotIn("c", supernames.read(self.root)["names"])


class GoneTests(ContextCase):
    def test_a_fact_that_names_a_task_that_is_not_open_is_marked_in_the_index(self) -> None:
        self.rows = result(row("alpha-task"), row("beta-task"), row("gamma-task"))
        self.say("hello")
        self.say("teach", block({"op": "add", "shelf": "fact", "text": "beta-task is for the audit."}, {"op": "add", "shelf": "fact", "text": "gamma-task is for the demo."}, {"op": "add", "shelf": "fact", "text": "Nothing about tasks."}))
        self.say("x")
        self.assertIn("beta-task is for the audit.", self.sent())
        self.assertNotIn("(task", self.sent())
        self.rows["rows"][1]["status"] = "closed"
        del self.rows["rows"][2]
        self.say("y")
        text = self.sent()
        self.assertIn("beta-task is for the audit. (task closed)", text)
        self.assertNotIn("gamma-task", text)  # GOAL 7 (the person, 2026-12-01): a fact about an archived task is taken away, not marked
        self.assertIn("- [fact-0003] Nothing about tasks.\n", text + "\n")
        self.assertEqual(text.count("(task"), 1)
        self.assertNotIn("gamma-task", self.read("MEMORY.md"))
        self.assertIn("beta-task", self.read("MEMORY.md"))  # a closed task is still on the board: its fact stays, marked only in what the agent is given
        self.assertNotIn("(task", self.read("MEMORY.md"))
        said = [one for one in self.lines("learn") if "gamma-task" in str(one.get("text"))]
        self.assertEqual(len(said), 1)  # the person is told, once
        self.assertEqual((said[0].get("undo") or {}).get("op"), "undo")
        self.say("z")
        self.assertNotIn("Your home", self.sent())  # said once
        self.assertEqual(len([one for one in self.lines("learn") if "gamma-task" in str(one.get("text"))]), 1)

    def test_a_fact_about_an_archived_task_comes_back_with_the_undo(self) -> None:
        self.rows = result(row("alpha-task"), row("gamma-task"))
        self.say("hello")
        self.say("teach", block({"op": "add", "shelf": "fact", "text": "gamma-task is for the demo."}))
        self.say("x")
        del self.rows["rows"][1]
        self.say("y")
        self.assertNotIn("gamma-task", self.read("MEMORY.md"))
        line = [one for one in self.lines("learn") if "gamma-task" in str(one.get("text"))][0]
        done = supermemory.change_op(self.root, line["change"], "undo")
        self.assertTrue(done.get("ok"), done)
        self.assertIn("gamma-task", self.read("MEMORY.md"))

    def test_a_board_with_no_rows_takes_no_fact_away(self) -> None:
        self.rows = result(row("alpha-task"), row("gamma-task"))
        self.say("hello")
        self.say("teach", block({"op": "add", "shelf": "fact", "text": "gamma-task is for the demo."}))
        self.say("x")
        self.rows = result()
        self.say("y")
        self.assertIn("gamma-task", self.read("MEMORY.md"))

    def test_marked_matches_whole_names_only(self) -> None:
        self.assertEqual(supercontext.marked("see fix-login for it", set(), set(), {"fix-login"}), "see fix-login for it (task archived)")
        self.assertEqual(supercontext.marked("see fix-login-2 for it", set(), set(), {"fix-login"}), "see fix-login-2 for it")
        self.assertEqual(supercontext.marked("see fix-login for it", {"fix-login"}, set(), {"fix-login"}), "see fix-login for it")


class ReviewTests(ContextCase):
    def teach(self) -> None:
        self.say("teach", block(rule("Errors first.", "report"), {"op": "add", "shelf": "fact", "text": "A is for the audit."}))

    def test_the_first_ask_of_a_day_after_a_review_date_gives_one_line_once(self) -> None:
        self.teach()
        self.assertEqual(self.lines("review"), [])  # review date 2026-12-17
        self.when = datetime(2026, 12, 16, 9, 30)
        self.say("a day before")
        self.assertEqual(self.lines("review"), [])
        self.when = datetime(2026, 12, 17, 9, 30)
        self.say("the day")
        found = self.lines("review")
        self.assertEqual(len(found), 1)
        one = found[0]
        self.assertEqual((one["item"], one["shelf"], one["said"], one["review"], one["open"]), ("R1", "rule", "Errors first.", "2026-12-17", True))
        self.assertEqual((one["keep"], one["drop"]), ({"op": "keep", "item": "R1"}, {"op": "delete", "item": "R1"}))
        self.assertIn("Errors first.", one["text"])
        self.say("later that day")
        self.assertEqual(len(self.lines("review")), 1)  # once a day, however many asks
        self.when = datetime(2026, 12, 18, 9, 30)
        self.say("next day")
        self.assertEqual(len(self.lines("review")), 1)  # a new day, a new record: one line again (the oldest due item)

    def test_a_review_line_put_in_by_another_path_counts_as_the_one_of_the_day(self) -> None:
        """The second "Still want" of one day (seen in a scenario): a review line added with `add_lines` had not set the day, so the first ask added another."""
        self.teach()
        self.when = datetime(2026, 12, 17, 9, 30)
        line = supercontext.review_line(self.root, "2026-12-17")
        self.assertIsNotNone(line)
        self.brain.add_lines([line])
        self.say("the first ask of the day")
        self.say("and another")
        self.assertEqual(len(self.lines("review")), 1)
        self.when = datetime(2026, 12, 18, 9, 30)
        self.say("next day")
        self.assertEqual(len(self.lines("review")), 1)

    def test_a_summary_does_not_give_the_line_and_the_model_is_not_called_for_it(self) -> None:
        self.teach()
        self.when = datetime(2026, 12, 20, 9, 30)
        self.assertTrue(self.brain.summary()["ok"])
        self.reply("Summary.")
        self.assertEqual(self.lines("review"), [])
        calls = len(self.link.sent)
        self.say("now")
        self.assertEqual(len(self.lines("review")), 1)
        self.assertEqual(len(self.link.sent), calls + 1)  # the line cost no turn of its own

    def test_keep_pushes_the_review_date_ninety_days_and_the_line_closes(self) -> None:
        self.teach()
        self.when = datetime(2026, 12, 20, 9, 30)
        self.say("now")
        done = supercontext.learned(self.root, {"op": "keep", "item": "R1"}, "2026-12-20")
        self.assertEqual((done["ok"], done["review"]), (True, "2027-03-20"))
        self.assertIn("review 2027-03-20", self.read("INSTRUCTIONS.md"))
        self.assertIn("Errors first.", self.read("INSTRUCTIONS.md"))
        self.assertEqual(supermemory.review_of(self.root, "R1"), "2027-03-20")
        self.assertFalse(self.lines("review")[0]["open"])
        self.assertIsNone(self.lines("review")[0]["keep"])
        fact = supercontext.learned(self.root, {"op": "keep", "item": "fact-0001"}, "2026-12-20")
        self.assertEqual(fact["review"], "2027-03-20")
        self.assertIn("review: 2027-03-20\n", self.read("memory/fact-0001.md"))
        self.assertIn("A is for the audit.", self.read("memory/fact-0001.md"))
        self.assertEqual(supermemory.due_reviews(self.root, "2026-12-20"), [])
        self.say("later")
        self.assertEqual(self.lines("edit"), [])  # a change the board made is not an outside edit
        for bad in ("R9", "x/y", None, 5, "names.json"):
            self.assertFalse(supercontext.learned(self.root, {"op": "keep", "item": bad})["ok"], bad)

    def test_drop_is_the_delete_op_that_exists(self) -> None:
        self.teach()
        self.when = datetime(2026, 12, 20, 9, 30)
        self.say("now")
        done = supercontext.learned(self.root, self.lines("review")[0]["drop"], "2026-12-20")
        self.assertTrue(done["ok"], done)
        self.assertNotIn("[R1]", self.read("INSTRUCTIONS.md"))
        self.assertFalse(self.lines("review")[0]["open"])

    def test_the_oldest_due_item_goes_first(self) -> None:
        self.teach()
        self.when = datetime(2026, 12, 20, 9, 30)
        self.say("later", block(rule("Newer rule.")))
        due = supermemory.due_reviews(self.root, "2026-12-20")
        self.assertEqual([one["item"] for one in due], ["R1", "fact-0001"])


class RouteTests(ServeCase):
    def test_the_new_ops_need_the_paired_browser(self) -> None:
        self.assertEqual(self.request("POST", "/api/super/learned", {"op": "keep", "item": "R1"})[0], 403)
        cookie = self.pair()
        supermemory.apply(self.root, "ask", "t1", "teach", block(rule("Rule one.")), "2026-11-30")
        status, data, _ = self.request("POST", "/api/super/learned", {"op": "keep", "item": "R1"}, cookie=cookie)
        self.assertEqual((status, data["ok"]), (200, True))
        status, data, _ = self.request("POST", "/api/super/learned", {"op": "unname", "ref": "nothing"}, cookie=cookie)
        self.assertEqual((status, data["ok"], data["why"]), (200, False, "gone"))
        status, data, _ = self.request("POST", "/api/super/learned", {"op": "restore-written", "file": "INSTRUCTIONS.md"}, cookie=cookie)
        self.assertEqual((status, data["ok"], data["why"]), (200, False, "version"))
        status, data, _ = self.request("POST", "/api/super/learned", {"op": "trust-names"}, cookie=cookie)
        self.assertEqual((status, data["ok"]), (200, True))
        status, data, _ = self.request("POST", "/api/super/learned", {"op": "list"}, cookie=cookie)
        self.assertEqual((status, data["ok"]), (200, True))


if __name__ == "__main__":
    unittest.main()
