"""The Skills tab of the knowledge base window (2.0): the one data function, the take-in stand-in, the pins in the board's memory, the extreme cases, and what the page files must not do.

`core/skillintake.py` is written in step 7 of the goal. Here a stand-in with the same shape (`start`, `records`, `settle`; the record as INTERFACE 6d gives it) is put where `skillboard.intake()` looks.
"""

from __future__ import annotations

import json
import re
import time
import types
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest import mock

import support  # noqa: F401
from test_skillcatalog import CatalogCase

from core import messages, skillboard, skillcatalog, skillpins
from modules.task import companyview, skillsend
from modules.task.common import CommandError

PLACES = ["harness", "shelf", "company", "domain", "pack", "repo"]
WEB = Path(__file__).resolve().parents[1] / "engine" / "modules" / "task" / "web"


def record(state: str = "waits", keep: str = "") -> Dict[str, Any]:
    """A take-in record as `skillintake.records` gives it (INTERFACE 6d)."""
    return {"task": "take-in-supplier-notes", "slug": "supplier-notes", "origin": "supplier-notes.md", "origin_place": "repo", "origin_name": "repo_b", "to": "company", "state": state,
            "counts": {"knowledge": 1, "have": 0, "add": 1, "conflict": 1, "new": 2},
            "conflicts": [{"paragraph": "p7", "theirs": {"text": "Rerun only the failed partition.", "where": "supplier-notes.md, line 23"}, "ours": {"text": "Rerun the whole day.", "where": "acme-general, line 14", "skill": "acme-general"}, "keep": keep}],
            "skills": ["acme-general"], "generals": [{"name": "acme-everything", "allowed": False}]}


class StandIn:
    """What `core/skillintake.py` will be, as far as the board uses it."""

    def __init__(self, records: List[Dict[str, Any]]) -> None:
        self.rows, self.started, self.settled, self.allowed = records, [], [], []

    def records(self, root: Path) -> List[Dict[str, Any]]:
        return self.rows

    def start(self, root: Path, origin: str, session: str = "") -> Dict[str, str]:
        self.started.append(origin)
        return {"task": "take-in-x", "slug": "x"}

    def settle(self, root: Path, task: str, slug: str, paragraph: str, keep: str) -> None:
        self.settled.append((task, slug, paragraph, keep))

    def allow_general(self, root: Path, task: str, slug: str, name: str, on: bool = True) -> None:
        self.allowed.append((task, slug, name, on))


class DataTests(CatalogCase):
    def view(self, pins: Optional[List[str]] = None) -> Dict[str, Any]:
        return companyview.skills_tab(self.root, list(pins or []))

    def places(self, pins: Optional[List[str]] = None) -> Dict[str, Dict[str, Any]]:
        return {place["key"]: {row["name"]: row for row in place["skills"]} for place in self.view(pins)["places"]}

    def test_six_places_in_one_order_each_with_its_count(self) -> None:
        view = self.view()
        self.assertEqual([place["key"] for place in view["places"]], PLACES)
        self.assertEqual({place["key"]: place["count"] for place in view["places"]}, {"harness": 1, "shelf": 1, "company": 1, "domain": 1, "pack": 1, "repo": 1})
        self.assertEqual(view["total"], 6)
        self.assertEqual(sorted(view), ["gone", "pins", "places", "takein", "total"])

    def test_a_row_has_a_name_one_sentence_one_state_and_whether_it_is_pinned(self) -> None:
        row = self.places(["acme-general"])["company"]["acme-general"]
        self.assertEqual(row["about"], "A company rule")
        self.assertEqual((row["pinned"], row["pin"], row["state"], row["owner"], row["general"]), (True, True, "", "company", True))
        self.assertEqual(self.places()["company"]["acme-general"]["pinned"], False)

    def test_a_pin_by_name_whose_skill_is_gone_is_listed_apart_and_still_counted(self) -> None:
        view = self.view(["acme-general", "renamed-away"])
        self.assertEqual((view["pins"], view["gone"]), (["acme-general", "renamed-away"], ["renamed-away"]))

    def test_a_skill_that_another_covers_has_no_pin_and_the_covering_one_is_the_pinned(self) -> None:
        self.skill(self.repo_b / ".github" / "skills", "acme-general", "A repository's copy of the rule. Use when it is read.")
        rows = self.places(["acme-general"])
        self.assertEqual((rows["repo"]["acme-general"]["state"], rows["repo"]["acme-general"]["pin"], rows["repo"]["acme-general"]["pinned"]), ("covered", False, False))
        self.assertTrue(rows["company"]["acme-general"]["pinned"])
        self.assertEqual(self.view(["acme-general"])["gone"], [])

    def test_a_value_that_matches_nothing_marks_the_row_no_match(self) -> None:
        self.skill(self.kb / "company" / "skills", "acme-odd", "Odd. Use when asked.", "task-domain: nowhere\n")
        row = self.places()["company"]["acme-odd"]
        self.assertEqual((row["state"], row["unknown"]), ("nomatch", {"domains": ["nowhere"]}))

    def test_a_skill_whose_source_changed_is_marked_and_changed_wins_over_the_other_marks(self) -> None:
        origin = self.root / "origin.md"
        origin.write_text("one\n", encoding="utf-8")
        recorded = skillcatalog.origin_hash(origin)
        self.skill(self.kb / "company" / "skills", "acme-taken", "Taken in. Use when asked.", f"intake-origin: {origin}\nintake-sha256: {recorded}\ntask-domain: nowhere\n")
        self.assertEqual(self.places()["company"]["acme-taken"]["state"], "nomatch")
        origin.write_text("two\n", encoding="utf-8")
        row = self.places()["company"]["acme-taken"]
        self.assertEqual((row["state"], row["origin"]), ("changed", str(origin)))

    def test_an_original_in_a_repository_says_where_it_was_taken_in(self) -> None:
        original = self.repo_b / ".github" / "skills" / "shop-style"
        self.skill(self.kb / "company" / "skills", "acme-style", "Made from it. Use when asked.", f"intake-origin: {original}\nintake-sha256: {'0' * 64}\n")
        row = self.places()["repo"]["shop-style"]
        self.assertEqual((row["state"], row["taken_to"]), ("taken", {"to": "company", "name": "knowledge-base"}))

    def test_the_repository_place_says_nothing_is_taken_in_through_its_owner(self) -> None:
        row = self.places()["repo"]["shop-style"]
        self.assertEqual((row["owner"], row["owner_name"]), ("repo", "repo_b"))

    def test_a_skill_of_a_person_only_start_says_so(self) -> None:
        self.skill(self.kb / "company" / "skills", "acme-hand", "By hand. Use when asked.", "disable-model-invocation: true\n")
        self.assertTrue(self.places()["company"]["acme-hand"]["person"])
        self.assertFalse(self.places()["company"]["acme-general"]["person"])

    def test_the_pins_file_is_not_read_by_the_data_function(self) -> None:
        with mock.patch.object(skillpins, "read", side_effect=AssertionError("the pins file was read")):
            self.view(["acme-general"])


class CleanTests(CatalogCase):
    def test_a_text_from_a_skill_is_one_line_with_no_control_character_and_cut(self) -> None:
        text = "First <b>line</b>\n\x00second\x07 line. " + "word " * 300
        self.skill(self.kb / "company" / "skills", "acme-wild", "placeholder")
        page = self.kb / "company" / "skills" / "acme-wild" / "SKILL.md"
        page.write_text('---\nname: acme-wild\ndescription: ' + json.dumps(text) + "\n---\n", encoding="utf-8")
        row = next(one for one in companyview.skills_tab(self.root, [])["places"][2]["skills"] if one["name"] == "acme-wild")
        self.assertNotRegex(row["about"], r"[\x00-\x1f]")
        self.assertLessEqual(len(row["about"]), skillboard.ABOUT + 3)
        self.assertIn("<b>line</b>", row["about"])  # kept as it is: the page writes text, never HTML (see PageRules)

    def test_a_very_long_name_is_cut_in_python(self) -> None:
        self.assertEqual(len(skillboard.clean("n" * 500, companyview.NAME_MAX)), companyview.NAME_MAX + 3)
        self.assertEqual(skillboard.clean("a\n\tb\x00c  d", 50), "a b c d")
        self.assertEqual(skillboard.clean(None), "")

    def test_the_text_of_a_take_in_record_is_cleaned_and_cut_again(self) -> None:
        wild = record()
        wild["conflicts"][0]["theirs"]["text"] = "x\ny " * 400
        wild["origin"] = "a\x00b" * 100
        wild["counts"] = {"new": "many", "add": 2}
        with mock.patch.object(skillboard, "intake", lambda: StandIn([wild])):
            shown = companyview.skills_tab(self.root, [])["takein"][0]
        self.assertLessEqual(len(shown["conflicts"][0]["theirs"]["text"]), companyview.CONFLICT_TEXT + 3)
        self.assertNotIn("\n", shown["conflicts"][0]["theirs"]["text"])
        self.assertLessEqual(len(shown["origin"]), 123)
        self.assertEqual(shown["counts"], {"knowledge": 0, "have": 0, "add": 2, "conflict": 0, "new": 0})


class TakeInTests(CatalogCase):
    def test_the_records_come_through_in_their_order_and_a_copy_without_the_module_shows_none(self) -> None:
        with mock.patch.object(skillboard, "intake", lambda: StandIn([record("waits"), record("taken_in")])):
            shown = companyview.skills_tab(self.root, [])["takein"]
        self.assertEqual([item["state"] for item in shown], ["waits", "taken_in"])
        self.assertEqual(shown[0]["conflicts"][0]["keep"], "")
        with mock.patch.object(skillboard, "intake", side_effect=ImportError("none")):
            self.assertEqual(companyview.skills_tab(self.root, [])["takein"], [])
        with mock.patch.object(skillboard, "intake", lambda: types.SimpleNamespace(records=lambda root: 1 / 0)):
            self.assertEqual(companyview.skills_tab(self.root, [])["takein"], [])

    def test_start_takes_the_folder_of_a_repository_skill_from_the_catalog_and_never_from_the_page(self) -> None:
        stand = StandIn([])
        pins = skillsend.Pins(self.root)
        with mock.patch.object(skillboard, "intake", lambda: stand):
            done = skillsend.board_op(self.root, pins, {"op": "start", "kind": "repo", "name": "shop-style", "repo": "repo_b"})
            self.assertEqual((done["task"], done["slug"]), ("take-in-x", "x"))
            self.assertEqual(stand.started, [str(self.repo_b / ".github" / "skills" / "shop-style")])
            for bad in ({"op": "start", "kind": "repo", "name": "shop-style", "repo": "repo_a"}, {"op": "start", "kind": "repo", "name": "acme-general", "repo": "knowledge-base"}, {"op": "start", "kind": "x"}, {"op": "start"}):
                with self.assertRaises(CommandError, msg=str(bad)):
                    skillsend.board_op(self.root, pins, bad)
            skillsend.board_op(self.root, pins, {"op": "start", "kind": "path", "path": "/somewhere/notes.md"})
            self.assertEqual(stand.started[-1], "/somewhere/notes.md")

    def test_keep_goes_to_settle_and_only_in_its_form(self) -> None:
        stand = StandIn([record("waits")])
        pins = skillsend.Pins(self.root)
        with mock.patch.object(skillboard, "intake", lambda: stand):
            done = skillsend.board_op(self.root, pins, {"op": "keep", "task": "take-in-supplier-notes", "slug": "supplier-notes", "paragraph": "p7", "keep": "theirs"})
            self.assertEqual(stand.settled, [("take-in-supplier-notes", "supplier-notes", "p7", "theirs")])
            self.assertEqual(done["view"]["takein"][0]["task"], "take-in-supplier-notes")
            for bad in ({"keep": "both"}, {"paragraph": "7"}, {"task": "../x"}, {"slug": ""}):
                body = {"op": "keep", "task": "take-in-supplier-notes", "slug": "supplier-notes", "paragraph": "p7", "keep": "ours", **bad}
                with self.assertRaises(CommandError, msg=str(bad)):
                    skillsend.board_op(self.root, pins, body)
        self.assertEqual(len(stand.settled), 1)

    def test_a_draft_with_no_attribute_is_allowed_by_name_through_the_module(self) -> None:
        stand = StandIn([record("waits")])
        pins = skillsend.Pins(self.root)
        with mock.patch.object(skillboard, "intake", lambda: stand):
            done = skillsend.board_op(self.root, pins, {"op": "allow", "task": "take-in-supplier-notes", "slug": "supplier-notes", "name": "acme-everything"})
            self.assertEqual(done["view"]["takein"][0]["generals"], [{"name": "acme-everything", "allowed": False}])
            self.assertEqual(stand.allowed, [("take-in-supplier-notes", "supplier-notes", "acme-everything", True)])
            with self.assertRaises(CommandError):
                skillsend.board_op(self.root, pins, {"op": "allow", "task": "t", "slug": "s", "name": "../x"})

    def test_a_copy_that_cannot_take_in_says_so(self) -> None:
        with mock.patch.object(skillboard, "intake", side_effect=ImportError("none")):
            with self.assertRaises(CommandError):
                skillsend.board_op(self.root, skillsend.Pins(self.root), {"op": "start", "kind": "path", "path": "/x"})

    def test_an_unknown_op_is_refused(self) -> None:
        with self.assertRaises(CommandError):
            skillsend.board_op(self.root, skillsend.Pins(self.root), {"op": "delete"})


class PinsTests(CatalogCase):
    def test_the_file_is_read_when_the_board_starts_and_again_only_for_a_notice_or_a_click(self) -> None:
        skillpins.write(self.root, ["acme-general"])
        with mock.patch.object(skillpins, "read", wraps=skillpins.read) as read:
            pins = skillsend.Pins(self.root)
            self.assertEqual((pins.names, read.call_count), (["acme-general"], 1))
            for _ in range(500):  # a page open, a menu, a view, a stream beat: nothing reads the file
                pins.snapshot()
                companyview.skills_tab(self.root, pins.snapshot()[1])
                skillsend.menu_all(self.root, pins.snapshot()[1])
                skillsend.board_op(self.root, pins, {"op": "view"})
            self.assertEqual(read.call_count, 1)
            skillpins.write(self.root, ["acme-general", "harness-listed"])
            self.assertTrue(pins.heard())
            self.assertEqual((pins.names, read.call_count), (["acme-general", "harness-listed"], 2))
            self.assertFalse(pins.heard(), "the same file again: nothing changed")
            skillsend.board_op(self.root, pins, {"op": "pin", "name": "shop-style", "on": True})
            self.assertEqual(pins.names, ["acme-general", "harness-listed", "shop-style"])
            self.assertEqual(json.loads(skillpins.path(self.root).read_text(encoding="utf-8")), {"pins": pins.names})

    def test_the_revision_moves_only_when_the_pins_change(self) -> None:
        pins = skillsend.Pins(self.root)
        self.assertEqual(pins.snapshot(), (0, []))
        skillsend.board_op(self.root, pins, {"op": "pin", "name": "acme-general", "on": True})
        skillsend.board_op(self.root, pins, {"op": "pin", "name": "acme-general", "on": True})  # pinned already: the same list
        self.assertEqual(pins.snapshot()[1], ["acme-general"])
        before = pins.snapshot()[0]
        skillsend.board_op(self.root, pins, {"op": "pin", "name": "acme-general", "on": False})
        self.assertGreater(pins.snapshot()[0], before)
        self.assertEqual(pins.snapshot()[1], [])

    def test_a_pin_needs_a_skill_that_exists_but_an_unpin_of_a_gone_one_goes_through(self) -> None:
        pins = skillsend.Pins(self.root)
        with self.assertRaises(CommandError):
            skillsend.board_op(self.root, pins, {"op": "pin", "name": "no-such-skill", "on": True})
        with self.assertRaises(CommandError):
            skillsend.board_op(self.root, pins, {"op": "pin", "name": "../x", "on": True})
        skillpins.write(self.root, ["gone-skill"])
        pins = skillsend.Pins(self.root)
        done = skillsend.board_op(self.root, pins, {"op": "pin", "name": "gone-skill", "on": False})
        self.assertEqual((pins.names, done["view"]["pins"], done["view"]["gone"]), ([], [], []))

    def test_a_covered_copy_cannot_be_pinned_by_its_name_alone(self) -> None:
        self.skill(self.repo_b / ".github" / "skills", "acme-general", "Copy. Use when read.")
        pins = skillsend.Pins(self.root)
        skillsend.board_op(self.root, pins, {"op": "pin", "name": "acme-general", "on": True})
        rows = {(place["key"], row["name"]): row for place in companyview.skills_tab(self.root, pins.names)["places"] for row in place["skills"]}
        self.assertTrue(rows[("company", "acme-general")]["pinned"])
        self.assertFalse(rows[("repo", "acme-general")]["pinned"])


class MenuTests(CatalogCase):
    def test_with_nothing_pinned_it_lists_the_harness_the_company_and_the_packs_sorted_by_name(self) -> None:
        listed, every = skillsend.menu_all(self.root, [])
        names = [item["name"] for item in listed]
        self.assertEqual(names, sorted(names))
        self.assertEqual(sorted(names), ["acme-general", "demotracker-ticket", "generic-kinds", "harness-listed"])  # not a domain's, not a repository's
        self.assertEqual(every, len(names))
        self.assertTrue(all(item["pinned"] is False for item in listed))

    def test_what_a_pick_puts_in_the_box_names_the_file_for_a_skill_copilot_does_not_list(self) -> None:
        said = {item["name"]: item["said"] for item in skillsend.menu(self.root)}
        self.assertEqual(said["harness-listed"], "/harness-listed")
        self.assertEqual(said["acme-general"], "Use the skill acme-general: read `knowledge-base/company/skills/acme-general/SKILL.md` and follow it.")
        self.assertEqual(said["generic-kinds"], "Use the skill generic-kinds: read `.harness/skills/generic-kinds/SKILL.md` and follow it.")  # as kindskills.call says it

    def test_with_pins_it_lists_only_the_pinned_that_exist_in_the_order_pinned(self) -> None:
        listed, every = skillsend.menu_all(self.root, ["shop-style", "gone-one", "acme-general", "harness-listed"])
        self.assertEqual([item["name"] for item in listed], ["shop-style", "acme-general", "harness-listed"])  # a pin on a repository's skill is the person's word; the gone one is not listed
        self.assertTrue(all(item["pinned"] for item in listed))
        self.assertEqual(every, 4, "the total is what the menu would list with nothing pinned")

    def test_a_pinned_name_that_a_taken_in_skill_covers_lists_the_taken_in_one(self) -> None:
        self.skill(self.repo_b / ".github" / "skills", "acme-general", "Copy. Use when read.")
        listed = skillsend.menu(self.root, ["acme-general"])
        self.assertEqual([item["said"] for item in listed], ["Use the skill acme-general: read `knowledge-base/company/skills/acme-general/SKILL.md` and follow it."])

    def test_a_skill_only_a_person_starts_keeps_its_mark_in_both_menus(self) -> None:
        self.skill(self.kb / "company" / "skills", "acme-hand", "By hand. Use when asked.", "disable-model-invocation: true\n")
        for pins in ([], ["acme-hand"]):
            found = {item["name"]: item for item in skillsend.menu(self.root, pins)}
            self.assertTrue(found["acme-hand"]["person"], pins)

    def test_a_skill_for_agents_only_is_left_out_unless_it_is_pinned(self) -> None:
        self.skill(self.kb / "company" / "skills", "acme-agent", "Agents only. Use when asked.", "user-invocable: false\n")
        self.assertNotIn("acme-agent", [item["name"] for item in skillsend.menu(self.root)])
        self.assertEqual([item["name"] for item in skillsend.menu(self.root, ["acme-agent"])], ["acme-agent"])


class ExtremeTests(CatalogCase):
    def test_no_skill_at_all(self) -> None:
        import shutil

        for place in (self.root / ".github" / "skills", self.root / ".harness" / "skills", self.kb / "company" / "skills", self.kb / "domains", self.repo_b / ".github", self.repo_a / ".github"):
            shutil.rmtree(place, ignore_errors=True)
        shutil.rmtree(self.root / ".harness" / "toolpacks", ignore_errors=True)
        view = companyview.skills_tab(self.root, [])
        self.assertEqual((view["total"], [place["count"] for place in view["places"]], view["takein"]), (0, [0] * 6, []))
        self.assertEqual(skillsend.menu_all(self.root, []), ([], 0))

    def test_two_hundred_skills_come_in_one_small_answer_in_a_short_time(self) -> None:
        for number in range(200):
            self.skill(self.kb / "company" / "skills", f"acme-skill-{number:03d}", f"Skill number {number} does one thing for the shop. Use when step {number} comes.", "task-kind: dev\n")
        started = time.perf_counter()
        view = companyview.skills_tab(self.root, ["acme-skill-001", "acme-skill-199"])
        seconds = time.perf_counter() - started
        size = len(json.dumps(view))
        self.assertEqual(view["total"], 206)
        self.assertEqual([row["name"] for row in view["places"][2]["skills"]][:2], ["acme-general", "acme-skill-000"])
        self.assertLess(seconds, 1.5, "measured about 0.1 s on a laptop")
        self.assertLess(size, 150_000, "measured about 100 KB")

    def test_a_name_of_eighty_characters_is_kept_whole(self) -> None:
        name = "acme-" + "n" * 75
        self.assertEqual(len(name), 80)
        self.skill(self.kb / "company" / "skills", name, "Long name. Use when asked.")
        row = next(one for one in companyview.skills_tab(self.root, [name])["places"][2]["skills"] if one["name"] == name)
        self.assertTrue(row["pinned"])
        self.assertEqual([item["name"] for item in skillsend.menu(self.root, [name])], [name])


class PageRules(unittest.TestCase):
    """What the page files must hold: texts as text, no command, every word in both language files, the tab in its place."""

    def source(self, name: str) -> str:
        return (WEB / name).read_text(encoding="utf-8")

    def test_the_tab_writes_text_and_never_html(self) -> None:
        for name in ("companytab.js", "reply.js", "dock.js"):
            code = self.source(name)
            for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
                self.assertNotIn(banned, code, f"{name}: {banned}")

    def test_the_tab_asks_the_board_for_one_answer_and_parses_no_skill_file(self) -> None:
        tab = self.source("companytab.js")
        skills = tab[tab.index("function skills(stage, ctx)"):]
        for banned in ("frontmatter", "JSON.parse", "split(\". \")", "---"):
            self.assertNotIn(banned, skills)
        dock = self.source("dock.js")
        self.assertIn('SERVE.post("/api/skills", body)', dock)
        self.assertIn('"domains", "skills", "lookup"', dock, "the tab stands after Domains")

    def test_the_company_tab_has_no_skills_part_and_no_link_to_the_domains_tab(self) -> None:
        tab = self.source("companytab.js")
        draw = tab[tab.index("function draw("):tab.index("// ---- the Skills tab")]
        self.assertNotIn("skillsSection", tab)
        self.assertNotIn("goDomains", draw)
        self.assertNotIn("dock.co.skills", tab)

    def test_no_text_of_the_tab_shows_a_command(self) -> None:
        table = messages.table("en")
        for key, value in table.items():
            if key.startswith(("dock.sk.", "desk.rw.skill.line")):
                self.assertNotRegex(value, r"harness [a-z]+ [a-z]+|`harness", key)

    def test_every_word_the_page_asks_for_is_in_both_language_files_with_the_same_holes(self) -> None:
        en, zh = messages.table("en"), messages.table("zh")
        used = set()
        for name in ("companytab.js", "reply.js", "dock.js"):
            used.update(key for key in re.findall(r'\bt\("((?:dock\.sk|dock\.kb\.skills|desk\.rw\.skill\.line)[a-z0-9._]*)"', self.source(name)) if not key.endswith("."))  # a key that ends in a dot is the front of a family, listed below
        for family, suffixes in (("dock.sk.place.", PLACES), ("dock.sk.when.", PLACES), ("dock.sk.path.", PLACES), ("dock.sk.keeper.", PLACES), ("dock.sk.by.", ["harness", "company", "domain", "pack", "repo"]),
                                 ("dock.sk.card.", ["kinds", "domains", "systems", "repos"])):
            used.update(family + suffix for suffix in suffixes)
        self.assertGreater(len(used), 50)
        for key in sorted(used):
            self.assertTrue(key in en, key)
            self.assertTrue(key in zh, key)
            self.assertEqual(sorted(re.findall(r"\{(\w+)\}", en[key])), sorted(re.findall(r"\{(\w+)\}", zh[key])), key)

    def test_the_menu_has_one_line_that_leads_to_the_tab_only_while_nothing_is_pinned(self) -> None:
        code = self.source("reply.js")
        self.assertIn('DOCK.kbWindow("skills")', code)
        self.assertIn("if (skill.pinned)", code)
        self.assertLess(code.index("if (skill.pinned)"), code.index('t("desk.rw.skill.line")'))

    def test_the_picker_of_a_take_in_may_choose_one_text_file(self) -> None:
        self.assertIn('chooseOnPage("text", "", done)', self.source("dock.js"))

    def test_the_stream_store_knows_the_topic(self) -> None:
        self.assertIn('topic === "skillpins"', self.source("store.js"))


if __name__ == "__main__":
    unittest.main()
