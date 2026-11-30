"""The super agent changes its own home (`modules/task/supermemory.py`): the block, the checks, the old versions, undo and redo, the correction turn, and what the chat shows."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest import mock

import support  # noqa: F401 - puts the engine on the path
from modules.task import superbrain, superhome, supermemory
from test_boardserve import ServeCase
from test_superbrain import BrainCase

DAY = "2026-11-30"
HOME = ".workspace/super"
WORDS = "ab " * 67 + "c"  # 202 characters that do not look like a secret to core/redact.py


def block(*ops: Any, say: str = "ok") -> str:
    return "<harness-home>" + json.dumps({"say": say, "ops": list(ops)}, ensure_ascii=False) + "</harness-home>"


class MemoryCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "repo"
        self.root.mkdir()
        self.turn = 0
        patch = mock.patch.object(supermemory, "language", return_value="en")  # the label in the file follows the board's language: the tests pin it
        patch.start()
        self.addCleanup(patch.stop)

    def apply(self, *ops: Any, kind: str = "ask", say: str = "ok", words: str = "please") -> Optional[Dict[str, Any]]:
        self.turn += 1
        return supermemory.apply(self.root, kind, f"t{self.turn}", words, "Fine, noted.\n" + block(*ops, say=say), DAY)

    def read(self, rel: str) -> Optional[str]:
        target = self.root / HOME / rel
        return target.read_text(encoding="utf-8") if target.is_file() else None

    def files(self) -> List[str]:
        base = self.root / HOME
        return sorted(p.relative_to(base).as_posix() for p in base.rglob("*") if p.is_file()) if base.exists() else []

    def codes(self, found: Optional[Dict[str, Any]]) -> List[str]:
        return [one["code"] for one in (found or {}).get("skipped", [])]

    def rule(self, text: str = "Report errors first.", when: str = "report") -> Dict[str, Any]:
        return {"op": "add", "shelf": "rule", "when": when, "text": text}


class BlockTests(MemoryCase):
    def test_the_block_is_cut_out_and_parsed_once_and_a_bad_one_is_one_bad_block(self) -> None:
        shown, found = supermemory.split("Hello.\n" + block({"op": "drop", "id": "R1"}, say=WORDS) + "\nBye.")
        self.assertEqual(shown, "Hello.\n\nBye.")
        self.assertEqual(found["ops"], [{"op": "drop", "id": "R1"}])
        self.assertLessEqual(len(found["say"]), supermemory.MAX_SAY)
        self.assertEqual(supermemory.split("no block"), ("no block", None))
        self.assertEqual(supermemory.split("a <harness-home>{not json}</harness-home> b"), ("a  b", {"bad": "bad"}))
        self.assertEqual(supermemory.split("a <harness-home>[1]</harness-home>")[1], {"bad": "bad"})
        self.assertEqual(supermemory.split("a <harness-home>" + "x" * (supermemory.MAX_BLOCK + 1) + "</harness-home>")[1], {"bad": "big"})
        self.assertEqual(supermemory.split("a <harness-home>{\"ops\": [")[0], "a")  # not closed: cut out, nothing parsed
        self.assertEqual(supermemory.split("a <harness-home>" + "[" * 15000 + "</harness-home>")[1], {"bad": "bad"})  # nested too deep: no exception
        self.assertEqual(supermemory.split(block({"op": "add"}) + block({"op": "drop", "id": "R9"}))[1]["ops"], [{"op": "drop", "id": "R9"}])  # the last block counts

    def test_a_bad_block_writes_nothing_and_says_why_a_block_without_ops_is_nothing(self) -> None:
        found = supermemory.apply(self.root, "ask", "t1", "x", "a <harness-home>{oops}</harness-home>", DAY)
        self.assertEqual((found["change"], self.codes(found), self.files()), (None, ["bad"], []))
        self.assertIsNone(supermemory.apply(self.root, "ask", "t1", "x", block(), DAY))
        self.assertIsNone(supermemory.apply(self.root, "ask", "t1", "x", "plain answer", DAY))
        self.assertEqual(self.files(), [])


class SayTests(unittest.TestCase):
    def test_a_long_summary_is_cut_at_a_word_with_an_ellipsis(self) -> None:
        text = "Reports have three lines at most and no tables; 'the login one' means customer-orders-nightly"
        out = supermemory.short_say(text)
        self.assertLessEqual(len(out), supermemory.MAX_SAY)
        self.assertTrue(out.endswith("\u2026"))
        self.assertTrue(text.startswith(out[:-1]))
        self.assertIn(out[:-1].split(" ")[-1], text.split(" "))  # a whole word ends it
        self.assertEqual(supermemory.short_say("short"), "short")
        self.assertEqual(len(supermemory.short_say("汇" * 200)), supermemory.MAX_SAY)  # no spaces: cut at the limit


class WriteTests(MemoryCase):
    def test_add_writes_a_rule_a_fact_and_a_skill_with_the_notes_code_writes(self) -> None:
        found = self.apply(self.rule(), {"op": "add", "shelf": "fact", "text": "report-cleanup is for the audit."},
                           {"op": "add", "shelf": "skill", "name": "weekly", "text": "Weekly\nSay what changed since Monday."}, say="Noted three things.")
        self.assertEqual((found["change"], found["counts"], found["skipped"], found["say"]), ("H1", {"set": 0, "add": 3, "drop": 0}, [], "Noted three things."))
        self.assertEqual(self.read("INSTRUCTIONS.md"), "- [R1] 〔when reporting〕Report errors first.\n  <!-- said · 2026-11-30 t1 · H1 · review 2026-12-30 -->\n")
        self.assertEqual(self.read("memory/fact-0001.md"), "---\nid: fact-0001\nfrom: said · 2026-11-30 t1 · H1\nreview: 2026-12-30\n---\nreport-cleanup is for the audit.\n")
        self.assertEqual(self.read("skills/weekly/SKILL.md"), "Weekly\nSay what changed since Monday.\n")
        self.assertEqual(self.read("MEMORY.md"), "# Memory\n\n- [fact-0001] report-cleanup is for the audit.\n")
        self.assertIn("kind\":\"home\"", self.read(f"journal/{superhome.local_day()}.jsonl").replace(" ", ""))

    def test_the_label_follows_the_language_and_either_label_is_read_back(self) -> None:
        self.apply(self.rule(when="always"), self.rule("Send tests.", "send:dev"))
        text = self.read("INSTRUCTIONS.md")
        self.assertIn("〔when sending to dev tasks〕Send tests.", text)
        for label in ("一直", "汇报时", "回答时", "发给dev任务时加上", "send:qa", "answer", "when answering"):
            self.assertIsNotNone(supermemory.tag_key(label), label)
        for bad in ("whenever", "send:nothing", "", None, 3):
            self.assertIsNone(supermemory.tag_key(bad), bad)

    def test_set_and_drop_keep_the_old_version_first_and_change_what_was_named(self) -> None:
        self.apply(self.rule(), {"op": "add", "shelf": "fact", "text": "one"})
        before = self.read("INSTRUCTIONS.md")
        found = self.apply({"op": "set", "id": "R1", "when": "answer", "text": "Answer without tables."}, {"op": "set", "id": "fact-0001", "text": "two"}, kind="redo")
        self.assertEqual(found["counts"], {"set": 2, "add": 0, "drop": 0})
        self.assertIn("〔when answering〕Answer without tables.\n  <!-- redo · 2026-11-30 t2 · H2 · review 2026-12-30 -->", self.read("INSTRUCTIONS.md"))
        saved = {name: self.read(name) for name in self.files() if name.startswith("memory/archive/R1.v")}
        self.assertEqual(list(saved.values()), [before])  # the old version is stored as it was
        self.assertIn("two", self.read("memory/fact-0001.md"))
        found = self.apply({"op": "drop", "id": "R1"}, {"op": "drop", "id": "fact-0001"})
        self.assertEqual((found["counts"], self.read("INSTRUCTIONS.md").strip(), self.read("memory/fact-0001.md")), ({"set": 0, "add": 0, "drop": 2}, "", None))
        self.assertEqual(self.read("MEMORY.md"), "# Memory\n")
        self.assertTrue(any(name.startswith("memory/archive/fact-0001.v2") for name in self.files()))
        again = self.apply(self.rule("New one."))
        self.assertEqual(again["skipped"], [])
        self.assertIn("[R2]", self.read("INSTRUCTIONS.md"))  # an id that was taken away is not given again

    def test_counts_are_what_was_written_and_not_what_the_agent_said(self) -> None:
        found = self.apply(self.rule("a one."), self.rule("b two.", "always"), say="I added one rule.")
        self.assertEqual(found["say"], "I added one rule.")
        self.assertEqual(found["counts"], {"set": 0, "add": 2, "drop": 0})
        self.assertEqual(supermemory.public(self.root, found)["counts"], {"set": 0, "add": 2, "drop": 0})
        found = self.apply({"op": "drop", "id": "R9"}, self.rule("c three."), say="Dropped two rules.")
        self.assertEqual((found["counts"], self.codes(found)), ({"set": 0, "add": 1, "drop": 0}, ["id"]))

    def test_turns_that_may_not_change_the_home_write_nothing(self) -> None:
        for kind in ("report", "summary", "stop", ""):
            self.assertIsNone(self.apply(self.rule(), kind=kind), kind)
        self.assertEqual(self.files(), [])

    def test_an_op_that_cannot_be_applied_is_dropped_with_its_reason_and_the_others_go_on(self) -> None:
        self.apply(self.rule("keep."))
        found = self.apply(self.rule(WORDS), self.rule("tagged.", "whenever"), {"op": "set", "id": "R77", "text": "a"}, {"op": "add", "shelf": "recipe", "text": "a"}, {"op": "frobnicate"})
        self.assertEqual((found["change"], found["counts"], self.codes(found)), ("H2", {"set": 0, "add": 0, "drop": 0}, ["long", "tag", "id", "shelf", "op"]))
        found = self.apply({"op": "add", "shelf": "fact", "text": WORDS}, {"op": "add", "shelf": "skill", "name": "big", "text": "zz " * 501}, {"op": "set", "id": "big/template.md", "text": "z " * 1501},
                           {"op": "add", "shelf": "rule", "text": "   "}, {"op": "add", "shelf": "skill", "name": "Bad Name", "text": "t"})
        self.assertEqual(self.codes(found), ["long", "long", "id", "empty", "name"])
        found = self.apply({"op": "set", "id": "R1", "text": "keep."})
        self.assertEqual((self.codes(found), found["counts"]["set"]), (["same"], 0))  # nothing would change
        found = self.apply({"op": "set", "id": "R1", "text": "other."}, {"op": "set", "id": "R1", "text": "third."})
        self.assertEqual((self.codes(found), found["counts"]["set"]), (["dup"], 1))  # one item once in a change

    def test_more_than_five_ops_in_a_turn_only_the_first_five_are_applied(self) -> None:
        found = self.apply(*[self.rule(f"rule {n}.") for n in range(8)])
        self.assertEqual((found["counts"]["add"], self.codes(found)), (5, ["many"]))
        self.assertEqual(self.read("INSTRUCTIONS.md").count("- [R"), 5)

    def test_the_limits_of_the_shelves_hold_and_taking_one_away_in_the_same_change_makes_room(self) -> None:
        for number in range(0, supermemory.MAX_RULES, 4):
            self.apply(*[self.rule(f"r{number + n}.", "always") for n in range(4)])
        self.assertEqual(self.read("INSTRUCTIONS.md").count("- [R"), supermemory.MAX_RULES)
        self.assertEqual(self.codes(self.apply(self.rule("one too many."))), ["full"])
        found = self.apply({"op": "drop", "id": "R1"}, self.rule("fits now."))
        self.assertEqual((found["counts"], found["skipped"]), ({"set": 0, "add": 1, "drop": 1}, []))
        for number in range(0, supermemory.MAX_FACTS, 4):
            self.apply(*[{"op": "add", "shelf": "fact", "text": f"f{number + n}"} for n in range(4)])
        self.assertEqual(self.codes(self.apply({"op": "add", "shelf": "fact", "text": "too many"})), ["full"])
        for number in range(0, supermemory.MAX_SKILLS, 4):
            self.apply(*[{"op": "add", "shelf": "skill", "name": f"s{number + n}", "text": "t"} for n in range(4)])
        self.assertEqual(self.codes(self.apply({"op": "add", "shelf": "skill", "name": "s99", "text": "t"})), ["full"])

    def test_the_rules_together_may_not_pass_the_total(self) -> None:
        for number in range(10):
            self.apply(self.rule("ab " * 66 + "c", "always"))
        text = self.read("INSTRUCTIONS.md")
        self.assertEqual(text.count("- [R"), 10)  # 10 x 199 = 1990
        self.assertEqual(self.codes(self.apply(self.rule("v " * 10, "always"))), ["full"])

    def test_nothing_outside_the_free_zone_can_be_named(self) -> None:
        self.apply(self.rule())
        names = ("names.json", "loops.json", "journal/2026-11-30.jsonl", "skills/x/steps.json", "settings.json", "home.json", "orders.md", "memory/names.json", "../x", "/etc/passwd", "memory/archive/R1.v1.20261130.txt")
        ops = [{"op": op, "id": name, "text": "x"} for name in names for op in ("set", "drop")] + [{"op": "set", "path": "names.json", "text": "x"}, {"op": "add", "shelf": "skill", "name": "../names", "text": "x"},
                                                                                                    {"op": "add", "shelf": "skill", "name": "x/steps.json", "text": "x"}, {"op": "set", "id": "x/steps.json", "text": "x"}]
        before = self.files()
        for start in range(0, len(ops), 5):
            found = self.apply(*ops[start:start + 5])
            self.assertEqual(found["counts"], {"set": 0, "add": 0, "drop": 0})
            self.assertTrue(all(code in ("path", "id", "name", "many") for code in self.codes(found)), self.codes(found))
        self.assertEqual([name for name in self.files() if not name.startswith("memory/archive/changes") and not name.startswith("journal/")], [name for name in before if not name.startswith("memory/archive/changes") and not name.startswith("journal/")])

    def test_secrets_are_replaced_before_anything_is_written(self) -> None:
        found = self.apply(self.rule("Use api_key=sk-abcdef1234567890abcdef when asked."), {"op": "add", "shelf": "fact", "text": "the password=hunter2secret is on the wiki"}, words="my password=hunter2secret")
        self.assertEqual(found["counts"]["add"], 2)
        for name in self.files():
            self.assertNotIn("hunter2secret", self.read(name), name)
            self.assertNotIn("sk-abcdef1234567890abcdef", self.read(name), name)

    def test_a_template_of_a_shipped_kind_is_changed_in_the_home_only(self) -> None:
        shipped = self.root / superhome.TEMPLATE_DIR.replace("templates/super", "templates/super") / "en" / "skills" / "send-dev"
        shipped.mkdir(parents=True)
        (shipped / "template.md").write_text("Goal: {goal}\n", encoding="utf-8")
        found = self.apply({"op": "set", "id": "send-dev/template.md", "text": "Goal: {goal}\nRun the tests."})
        self.assertEqual((found["counts"]["set"], self.read("skills/send-dev/template.md")), (1, "Goal: {goal}\nRun the tests.\n"))
        self.assertEqual((shipped / "template.md").read_text(encoding="utf-8"), "Goal: {goal}\n")


class UndoTests(MemoryCase):
    def test_undo_puts_every_item_back_exactly_and_redo_writes_the_change_again(self) -> None:
        self.apply(self.rule("first."), {"op": "add", "shelf": "fact", "text": "old fact"})
        base = {name: self.read(name) for name in ("INSTRUCTIONS.md", "memory/fact-0001.md", "MEMORY.md")}
        found = self.apply({"op": "set", "id": "R1", "when": "answer", "text": "second."}, {"op": "drop", "id": "fact-0001"}, self.rule("third."), {"op": "add", "shelf": "skill", "name": "newone", "text": "S"})
        after = {name: self.read(name) for name in ("INSTRUCTIONS.md", "memory/fact-0001.md", "MEMORY.md", "skills/newone/SKILL.md")}
        self.assertEqual(supermemory.public(self.root, found)["state"], "applied")
        undone = supermemory.change_op(self.root, found["change"], "undo", DAY)
        self.assertEqual((undone["ok"], undone["state"]), (True, "undone"))
        self.assertEqual({name: self.read(name) for name in base}, base)
        self.assertIsNone(self.read("skills/newone/SKILL.md"))
        self.assertEqual(supermemory.public(self.root, found)["state"], "undone")
        self.assertEqual(supermemory.change_op(self.root, found["change"], "undo", DAY)["why"], "state")  # twice is refused
        again = supermemory.change_op(self.root, found["change"], "redo", DAY)
        self.assertEqual((again["ok"], again["state"]), (True, "applied"))
        self.assertEqual({name: self.read(name) for name in after}, after)
        self.assertEqual(supermemory.change_op(self.root, found["change"], "redo", DAY)["why"], "state")

    def test_an_undo_after_a_later_edit_is_refused_and_nothing_is_written(self) -> None:
        found = self.apply(self.rule("first."), {"op": "add", "shelf": "fact", "text": "a fact"})
        self.apply({"op": "set", "id": "fact-0001", "text": "edited later"})
        snapshot = {name: self.read(name) for name in self.files() if not name.startswith("journal/")}
        refused = supermemory.change_op(self.root, found["change"], "undo", DAY)
        self.assertEqual((refused["ok"], refused["why"]), (False, "changed"))
        self.assertTrue(refused["reason"])
        self.assertEqual({name: self.read(name) for name in self.files() if not name.startswith("journal/")}, snapshot)
        text = self.read("INSTRUCTIONS.md")  # the person edits a rule by hand
        (self.root / HOME / "INSTRUCTIONS.md").write_text(text.replace("first.", "mine."), encoding="utf-8")
        self.assertEqual(supermemory.change_op(self.root, found["change"], "undo", DAY)["why"], "changed")
        self.assertEqual(supermemory.change_op(self.root, "H99", "undo", DAY)["why"], "gone")
        self.assertEqual(supermemory.change_op(self.root, "bad", "undo", DAY)["why"], "gone")
        self.assertEqual(supermemory.change_op(self.root, found["change"], "sideways", DAY)["why"], "op")

    def test_a_change_that_wrote_nothing_has_nothing_to_undo(self) -> None:
        found = self.apply({"op": "set", "id": "R9", "text": "x"})
        self.assertEqual(supermemory.change_op(self.root, found["change"], "undo", DAY)["why"], "empty-change")

    def test_restore_puts_an_old_version_back_byte_for_byte_and_delete_takes_an_item_away(self) -> None:
        self.apply(self.rule("v1 text."))
        original = self.read("INSTRUCTIONS.md")
        self.apply({"op": "set", "id": "R1", "text": "v2 text."})
        self.apply({"op": "set", "id": "R1", "text": "v3 text."})
        listed = supermemory.learned(self.root, {"op": "list"})
        item = listed["shelves"]["rule"][0]
        self.assertEqual((item["id"], item["text"], item["from"], item["said"], [one["n"] for one in item["versions"]]), ("R1", "v3 text.", "said", "please", [1, 2]))
        self.assertEqual([one["text"] for one in item["versions"]], ["v1 text.", "v2 text."])  # the panel shows the old words before the person puts one back
        self.assertTrue(all(set(one) == {"n", "date", "time", "text"} for one in item["versions"]))
        done = supermemory.learned(self.root, {"op": "restore", "item": "R1", "version": 1}, DAY)
        self.assertTrue(done["ok"], done)
        self.assertEqual(self.read("INSTRUCTIONS.md"), original)
        self.assertEqual(supermemory.learned(self.root, {"op": "restore", "item": "R1", "version": 9})["why"], "version")
        self.assertEqual(supermemory.learned(self.root, {"op": "restore", "item": "names.json", "version": 1})["why"], "id")
        gone = supermemory.learned(self.root, {"op": "delete", "item": "R1"}, DAY)
        self.assertEqual((gone["ok"], self.read("INSTRUCTIONS.md").strip()), (True, ""))
        back = supermemory.learned(self.root, {"op": "restore", "item": "R1", "version": 4}, DAY)  # a taken-away rule is made again
        self.assertTrue(back["ok"], back)
        self.assertEqual(self.read("INSTRUCTIONS.md"), original)
        self.assertTrue(supermemory.learned(self.root, {"op": "undo", "change": back["change"]}, DAY)["ok"])  # the person's own changes can be undone too
        self.assertEqual(supermemory.learned(self.root, {"op": "nothing"})["why"], "op")
        self.assertEqual(supermemory.learned(self.root, None)["why"], "op")

    def test_versions_are_kept_five_and_ninety_days(self) -> None:
        self.apply(self.rule("v1."))
        for n in range(2, 10):
            self.apply({"op": "set", "id": "R1", "text": f"v{n}."})
        kept = sorted(name for name in self.files() if name.startswith("memory/archive/R1.v"))
        self.assertEqual([name.split(".")[1] for name in kept], ["v4", "v5", "v6", "v7", "v8"])
        supermemory.apply(self.root, "ask", "late", "x", block({"op": "set", "id": "R1", "text": "much later."}), "2027-03-30")
        self.assertEqual([name for name in self.files() if name.startswith("memory/archive/R1.v")], ["memory/archive/R1.v9.20270330.txt"])


class BrainTests(BrainCase):
    def setUp(self) -> None:
        super().setUp()
        patch = mock.patch.object(supermemory, "language", return_value="en")
        patch.start()
        self.addCleanup(patch.stop)

    def reply(self, text: str, credits: float = 0.24) -> None:
        self.link.finish(text, credits)
        self.brain.talk()

    def read(self, rel: str) -> str:
        target = self.root / HOME / rel
        return target.read_text(encoding="utf-8") if target.is_file() else ""

    def test_an_answer_with_a_block_changes_the_home_once_and_the_chat_shows_the_change(self) -> None:
        self.brain.ask("From now on report errors first, and no tables.")
        self.reply(block({"op": "add", "shelf": "rule", "when": "report", "text": "Errors first."}, {"op": "add", "shelf": "rule", "when": "always", "text": "No tables."}, {"op": "add", "shelf": "rule", "when": "x", "text": "bad"}, say="Reports start with errors; no tables.") + "\nDone.")
        self.assertIn("[R1]", self.read("INSTRUCTIONS.md"))
        self.assertIn("[R2]", self.read("INSTRUCTIONS.md"))
        talk = self.brain.talk()
        agent = [one for one in talk["messages"] if one["role"] == "agent"][0]
        self.assertEqual(agent["text"], "Done.")  # the block is not shown
        home = agent["home"]
        self.assertEqual((home["change"], home["counts"], home["state"], home["say"]), ("H1", {"set": 0, "add": 2, "drop": 0}, "applied", "Reports start with errors; no tables."))
        self.assertEqual([(one["code"], one["op"]) for one in home["skipped"]], [("tag", "add")])
        self.assertEqual([(one["shelf"], one["tag"], one["before"], one["after"]) for one in home["items"]], [("rule", "report", None, "Errors first."), ("rule", "always", None, "No tables.")])
        self.brain.talk()
        self.assertEqual(self.read("INSTRUCTIONS.md").count("- [R"), 2)  # a second look does not write it again
        self.assertEqual(len(list((self.root / HOME / "memory/archive/changes").glob("*.json"))), 1)
        undone = supermemory.change_op(self.root, "H1", "undo", self.when.date().isoformat())
        self.assertTrue(undone["ok"])
        agent = [one for one in self.brain.talk()["messages"] if one["role"] == "agent"][0]
        self.assertEqual((agent["home"]["state"], agent["home"]["counts"]["add"]), ("undone", 2))

    def test_report_summary_and_stop_turns_with_a_block_write_nothing(self) -> None:
        self.assertTrue(self.brain.summary()["ok"])
        self.reply(block({"op": "add", "shelf": "rule", "text": "From a summary."}))
        self.assertTrue(self.brain.report()["ok"])
        self.reply(block({"op": "add", "shelf": "rule", "text": "From a report."}))
        self.assertFalse((self.root / HOME / "INSTRUCTIONS.md").exists())
        self.assertNotIn("home", [one for one in self.brain.talk()["messages"] if one["role"] == "agent"][0])

    def test_the_house_rules_and_the_memory_go_to_every_ask_turn_without_the_code_notes(self) -> None:
        self.brain.ask("one")
        self.assertNotIn("Your home", self.link.sent[0]["text"])  # an empty home says nothing
        self.reply(block({"op": "add", "shelf": "rule", "when": "report", "text": "Errors first."}, {"op": "add", "shelf": "fact", "text": "A is for the audit."}))
        self.brain.ask("two")
        text = self.link.sent[1]["text"]
        self.assertIn("Your home", text)
        self.assertIn("[R1] 〔when reporting〕Errors first.", text)
        self.assertIn("- [fact-0001] A is for the audit.", text)
        self.assertNotIn("<!--", text)
        self.assertTrue(text.endswith("Person asks: two"))

    def test_slash_redo_alone_is_answered_by_code_and_calls_nothing(self) -> None:
        self.brain.ask("teach")
        self.reply(block({"op": "add", "shelf": "rule", "text": "A rule."}))
        sent = len(self.link.sent)
        for words in ("/redo", "  /redo  "):
            got = self.brain.ask(words)
            self.assertEqual((got["ok"], got["answered"], bool(got["text"])), (True, True, True))
            self.assertEqual(self.brain.ask("", None, None, "H1")["answered"], True)
        self.assertEqual(len(self.link.sent), sent)
        self.assertEqual(self.brain.ask("/redo shorter please", None, None, "H99"), {"ok": False, "why": "change"})
        self.assertEqual(len(self.link.sent), sent)

    def test_a_correction_is_a_redo_turn_with_the_change_before_and_after_and_it_may_change_the_home(self) -> None:
        self.brain.ask("teach")
        self.reply(block({"op": "add", "shelf": "rule", "when": "report", "text": "Errors first."}))
        self.assertEqual(self.brain.ask("/redo", None, None, "H1")["answered"], True)
        got = self.brain.ask("/redo the waiting ones first", None, None, "H1")
        self.assertEqual(got, {"ok": True})
        sent = self.link.sent[-1]["text"]
        self.assertIn("Person corrects your change H1: the waiting ones first", sent)
        self.assertIn("- add R1 (when reporting): None -> 'Errors first.'", sent)
        self.assertIn("- R1: 'Errors first.'", sent)
        self.assertIn("Your home", sent)
        self.assertNotIn("Brief of", sent)
        self.reply(block({"op": "set", "id": "R1", "text": "Waiting ones first."}, say="Fixed the order."))
        self.assertIn("Waiting ones first.", self.read("INSTRUCTIONS.md"))
        messages = self.brain.talk()["messages"]
        mine = [one for one in messages if one.get("kind") == "redo"][0]
        self.assertEqual(mine["text"], "/redo the waiting ones first")
        agent = [one for one in messages if one["role"] == "agent"][-1]
        self.assertEqual((agent["home"]["change"], agent["home"]["counts"]), ("H2", {"set": 1, "add": 0, "drop": 0}))
        line = [json.loads(one) for one in (self.root / HOME / "journal").glob("*.jsonl").__next__().read_text(encoding="utf-8").splitlines()]
        homes = [one for one in line if one["kind"] == "home"]
        self.assertEqual((homes[-1]["change"], homes[-1]["via"], homes[-1]["words"], homes[-1]["redo_of"]), ("H2", "redo", "the waiting ones first", "H1"))
        first = [one for one in messages if one["role"] == "agent"][0]
        self.assertEqual((first["home"]["change"], first["home"]["redo_of"], first["home"]["fixed_by"]), ("H1", "", ["H2"]))  # the old line points at its correction
        self.assertEqual((agent["home"]["redo_of"], agent["home"]["fixed_by"]), ("H1", []))
        supermemory.change_op(self.root, "H2", "undo", "2026-11-30")  # a correction that was taken back is no correction
        self.assertEqual([one for one in self.brain.talk()["messages"] if one["role"] == "agent"][0]["home"]["fixed_by"], [])

    def test_without_a_button_slash_redo_corrects_the_newest_change_of_today(self) -> None:
        self.brain.ask("teach")
        self.reply(block({"op": "add", "shelf": "rule", "text": "A rule."}))
        self.assertEqual(self.brain.ask("/redo make it shorter"), {"ok": True})
        self.assertIn("Person corrects your change H1: make it shorter", self.link.sent[-1]["text"])

    def test_a_redo_turn_presses_nothing_even_with_proposals(self) -> None:
        pressed: List[Any] = []
        self.brain.run = lambda *args, **more: pressed.append(args) or []
        self.brain.ask("teach")
        self.reply(block({"op": "add", "shelf": "rule", "text": "A rule."}) + '\n<harness-proposals>[{"kind": "action", "task": "x", "action": "archive"}]</harness-proposals>')
        self.brain.tick()
        self.assertEqual(len(pressed), 1)  # an `ask` turn is carried out
        self.brain.ask("/redo shorter")
        self.reply(block({"op": "set", "id": "R1", "text": "Short."}) + '\n<harness-proposals>[{"kind": "action", "task": "x", "action": "archive"}]</harness-proposals>')
        self.brain.tick()
        self.assertEqual(len(pressed), 1)  # a `redo` turn is not
        self.assertIn("Short.", self.read("INSTRUCTIONS.md"))

    def test_when_the_daily_limit_is_reached_no_turn_is_made_for_a_correction(self) -> None:
        self.brain.ask("teach")
        self.reply(block({"op": "add", "shelf": "rule", "text": "A rule."}), credits=60.0)
        sent = len(self.link.sent)
        self.assertEqual(self.brain.ask("/redo shorter", None, None, "H1"), {"ok": False, "why": "limit"})
        self.assertEqual(len(self.link.sent), sent)

    def test_a_correction_typed_while_a_turn_runs_waits_and_goes_alone(self) -> None:
        self.brain.ask("teach")
        self.reply(block({"op": "add", "shelf": "rule", "text": "A rule."}))
        self.assertEqual(self.brain.ask("long one"), {"ok": True})  # a turn runs now
        queued = self.brain.ask("/redo shorter", None, None, "H1")
        self.assertEqual(queued["queued"], True)
        self.assertEqual(self.brain.ask("another")["queued"], True)
        self.link.finish("ok")
        self.brain.tick()
        self.assertIn("Person corrects your change H1: shorter", self.link.sent[-1]["text"])
        self.assertNotIn("another", self.link.sent[-1]["text"])
        self.link.finish("ok")
        self.brain.tick()
        self.assertTrue(self.link.sent[-1]["text"].endswith("Person asks: another"))

    def test_a_turn_kind_the_agent_may_not_edit_with_a_block_in_the_history_is_cut_too(self) -> None:
        self.brain.summary()
        self.reply("Short." + block({"op": "add", "shelf": "rule", "text": "x"}))
        agent = [one for one in self.brain.talk()["messages"] if one["role"] == "agent"][0]
        self.assertEqual(agent["text"], "Short.")


class RouteTests(ServeCase):
    def test_learned_needs_the_paired_browser_and_does_the_four_things(self) -> None:
        self.assertEqual(self.request("POST", "/api/super/learned", {"op": "list"})[0], 403)
        self.assertEqual(self.request("POST", "/api/super/learned", {"op": "list"}, origin="https://evil.example")[0], 403)
        cookie = self.pair()
        found = supermemory.apply(self.root, "ask", "t1", "teach", block({"op": "add", "shelf": "rule", "text": "Rule one."}), "2026-11-30")
        status, data, _ = self.request("POST", "/api/super/learned", {"op": "list"}, cookie=cookie)
        self.assertEqual((status, data["ok"], [one["id"] for one in data["shelves"]["rule"]], data["shelves"]["fact"]), (200, True, ["R1"], []))
        status, data, _ = self.request("POST", "/api/super/learned", {"op": "undo", "change": found["change"]}, cookie=cookie)
        self.assertEqual((status, data["ok"], data["change"], data["state"]), (200, True, "H1", "undone"))
        status, data, _ = self.request("POST", "/api/super/learned", {"op": "redo", "change": "H1"}, cookie=cookie)
        self.assertEqual(data["state"], "applied")
        status, data, _ = self.request("POST", "/api/super/learned", {"op": "delete", "item": "R1"}, cookie=cookie)
        self.assertTrue(data["ok"])
        status, data, _ = self.request("POST", "/api/super/learned", {"op": "restore", "item": "R1", "version": 1}, cookie=cookie)
        self.assertTrue(data["ok"], data)
        status, data, _ = self.request("POST", "/api/super/learned", {"op": "undo", "change": "H77"}, cookie=cookie)
        self.assertEqual((status, data["ok"], data["why"]), (200, False, "gone"))

    def test_ask_carries_the_change_to_correct(self) -> None:
        cookie = self.pair()
        with mock.patch.object(superbrain.Brain, "ask", return_value={"ok": True}) as spy:
            self.request("POST", "/api/super/ask", {"text": "/redo x", "redo": "H3"}, cookie=cookie)
        self.assertEqual(spy.call_args[0][0], "/redo x")
        self.assertEqual(spy.call_args[0][3], "H3")


if __name__ == "__main__":
    unittest.main()
