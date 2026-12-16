"""2.0: the company's skills and the tool packs' skills are read where they are kept, not copied to `.github/skills/`; a copy an older version made is moved to a backup folder, and only when the harness can prove it made it."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from typing import Dict, List

from support import HarnessTestCase

from core import company, readyitems, reinstall, skillcatalog, skillcheck, skillgroups, toolpacks
from test_toolpacks import make

SKILL = "---\nname: {name}\ndescription: 'Open a ticket in the tracker. Use when a task needs a ticket.'\ntype: workflow\nspecificTo: generic\n---\n\n# Ticket\n\nOpen one. See {name}.\n"
LEDGER = Path(".harness") / "runtime" / "company-copies.json"
SKILLS = Path(".github") / "skills"


def snapshot(folder: Path) -> Dict[str, object]:
    """Every file and link under a folder, to see that a second run changed nothing."""
    out: Dict[str, object] = {}
    for here, folders, files in os.walk(str(folder)):
        for name in folders + files:
            path = Path(here) / name
            out[path.relative_to(folder).as_posix()] = os.readlink(str(path)) if path.is_symlink() else (path.read_bytes() if path.is_file() else "dir")
    return out


class InPlaceCase(HarnessTestCase):
    """A knowledge base with a company skill, and a tool pack added on this computer with two skills; the old way is written by the old code's own steps (`old_*`)."""

    def setUp(self) -> None:
        super().setUp()
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.outside = Path(holder.name)
        self.kb = self.root / "knowledge-base"
        (self.kb / "company" / "skills" / "acme-ticket").mkdir(parents=True)
        (self.kb / "README.md").write_text("# kb\n", encoding="utf-8")
        (self.kb / "company" / "company.json").write_text('{ "skill_prefix": "acme" }\n', encoding="utf-8")
        (self.kb / "company" / "skills" / "acme-ticket" / "SKILL.md").write_text(SKILL.format(name="acme-ticket"), encoding="utf-8")
        (self.root / ".harness" / "policies" / "user.override.json").write_text(json.dumps({"skill_prefix": "acme"}), encoding="utf-8")
        self.pack = make(self.outside / "tracker", skills=("tracker-ticket", "tracker-note"))
        (self.pack / "skills" / "tracker-note" / "SKILL.md").write_text(SKILL.format(name="tracker-note") + "\nAlso: tracker-ticket.\n", encoding="utf-8")
        book = toolpacks.ledger(self.root)
        book["paths"].append(str(self.pack.resolve()))
        toolpacks._write_ledger(self.root, book)

    # what the older version did
    def old_company_copy(self, name: str = "acme-ticket") -> Path:
        place = self.root / SKILLS / name
        shutil.copytree(self.kb / "company" / "skills" / name, place)
        found = json.loads((self.root / LEDGER).read_text(encoding="utf-8")) if (self.root / LEDGER).is_file() else {"skills": [], "instructions": []}
        found["skills"] = sorted(set(found["skills"]) | {name})
        (self.root / LEDGER).parent.mkdir(parents=True, exist_ok=True)
        (self.root / LEDGER).write_text(json.dumps(found), encoding="utf-8")
        return place

    def old_pack_copies(self) -> List[str]:
        skills = toolpacks._skills(self.pack)
        names = {skill.name: toolpacks._final("acme", skill.name) for skill in skills}
        for skill in skills:
            for relative, data in toolpacks._render(skill, names).items():
                target = self.root / SKILLS / names[skill.name] / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
        book = toolpacks.ledger(self.root)
        book["packs"]["tracker"] = {"source": str(self.pack.resolve()), "version": "1.0.0", "skills": sorted(names.values()), "mcp": []}
        toolpacks._write_ledger(self.root, book)
        return sorted(names.values())

    def listed_here(self) -> List[str]:
        folder = self.root / SKILLS
        return sorted(item.name for item in folder.iterdir()) if folder.is_dir() else []

    def company_ledger(self) -> List[str]:
        return json.loads((self.root / LEDGER).read_text(encoding="utf-8")).get("skills", []) if (self.root / LEDGER).is_file() else []


class NothingIsCopied(InPlaceCase):
    def test_sync_puts_no_company_or_pack_skill_in_github_skills_and_the_catalog_names_each_once(self) -> None:
        result = company.sync(self.root)
        self.assertEqual(result["copied"], [])
        self.assertEqual(result["toolpacks"]["put"], [])
        self.assertEqual([name for name in self.listed_here() if name.startswith(("acme-", "tracker-"))], [])
        found = skillcatalog.entries(self.root)
        owners = {item["name"]: item["owner"] for item in found}
        self.assertEqual((owners["acme-ticket"], owners["tracker-ticket"], owners["tracker-note"]), ("company", "pack", "pack"), "a pack's skill keeps its own name: no company word in front")
        self.assertEqual(skillcatalog.twice(found), {})
        self.assertFalse([row for row in skillcheck.check_all(self.root, None) if "twice" in " ".join(row.get("errors") or [])])

    def test_a_pack_skill_is_found_by_the_provides_name_without_the_company_word(self) -> None:
        self.assertEqual(toolpacks._final_names(self.root, "tracker", self.pack), ["tracker-note", "tracker-ticket"])
        self.assertEqual(skillgroups.of_entry({"owner": "pack", "owner_name": "tracker"}), ("pack", "tracker"))
        self.assertEqual(skillgroups.of_entry({"owner": "company", "owner_name": "knowledge-base"}), ("company", ""))
        self.assertEqual(skillgroups.of_entry({"owner": "harness", "owner_name": ""}), ("harness", ""))

    def test_the_skills_row_counts_the_skills_of_the_knowledge_base(self) -> None:
        found = readyitems.company_skills(self.root, self.kb / "company", "acme", {})
        self.assertEqual([name for name, _path in found], ["acme-ticket"])


class LinksOutside(InPlaceCase):
    """A SKILL.md that is a link to a file outside its place is read by no reader of the skills (tester finding H3)."""

    def link(self, folder: Path) -> Path:
        target = self.outside / "elsewhere.md"
        target.write_text(SKILL.format(name=folder.name).replace("Open a ticket", "SECRETMARK Open a ticket"), encoding="utf-8")
        try:
            (folder / "SKILL.md").symlink_to(target)
        except (OSError, NotImplementedError):
            self.skipTest("this computer makes no links")
        return target

    def test_a_linked_pack_skill_is_not_named_by_the_gate_and_not_listed(self) -> None:
        from core import connections

        for name in ("tracker-note",):
            page = self.pack / "skills" / name / "SKILL.md"
            page.unlink()
            self.link(page.parent)
        self.assertEqual(connections.pack_skills(self.root, "tracker"), ["tracker-ticket"])
        self.assertNotIn("tracker-note", {item["name"] for item in skillcatalog.entries(self.root)})
        self.assertNotIn("SECRETMARK", json.dumps([skillcatalog.shown(item) for item in skillcatalog.entries(self.root)]))
        bad = {row["skill"]: row["errors"] for row in skillcheck.check_all(self.root)}
        self.assertTrue(bad["tracker-note"])

    def test_a_linked_company_skill_is_refused_by_the_check_a_sync_makes_and_not_read(self) -> None:
        page = self.kb / "company" / "skills" / "acme-ticket" / "SKILL.md"
        page.unlink()
        self.link(page.parent)
        self.assertNotIn("acme-ticket", {item["name"] for item in skillcatalog.entries(self.root)})
        self.assertTrue(skillcheck.check(page.parent, "acme")["errors"])
        self.assertEqual([item["skill"] for item in company.copies(self.root, self.kb / "company")["refused"]], ["acme-ticket"])


class OldCopies(InPlaceCase):
    def test_a_recorded_copy_that_is_the_same_as_its_source_is_moved_to_the_backup_and_leaves_the_ledger(self) -> None:
        self.old_company_copy()
        pack_copies = self.old_pack_copies()
        self.assertEqual(self.listed_here(), ["acme-ticket"] + pack_copies)
        before = snapshot(self.kb)
        result = company.sync(self.root)
        self.assertEqual(self.listed_here(), [], "Copilot lists none of them now")
        self.assertEqual(sorted(result["toolpacks"]["removed"]), sorted(["acme-ticket"] + pack_copies))
        self.assertEqual([path.name for path in (self.root / ".harness" / "runtime" / "company-backup").glob("*/*")], ["acme-ticket"])
        self.assertEqual(sorted(path.name for path in (self.root / ".harness" / "runtime" / "toolpack-backup").glob("*/skills/*")), pack_copies)
        self.assertEqual(self.company_ledger(), [])
        self.assertEqual(toolpacks.ledger(self.root)["packs"]["tracker"]["skills"], [])
        self.assertEqual(snapshot(self.kb), before, "the source is not touched")
        lines = result["toolpacks"]["lines"]
        self.assertEqual(len(lines), 1)
        self.assertTrue(all(word in lines[0] for word in ("3", "company-backup", "toolpack-backup")), lines)

    def test_a_copy_a_person_changed_is_kept_and_reported_and_the_rest_goes(self) -> None:
        place = self.old_company_copy()
        pack_copies = self.old_pack_copies()
        (place / "SKILL.md").write_text(SKILL.format(name="acme-ticket") + "\nMy own step.\n", encoding="utf-8")
        result = company.sync(self.root)
        self.assertTrue((place / "SKILL.md").read_text(encoding="utf-8").endswith("My own step.\n"))
        self.assertEqual(self.listed_here(), ["acme-ticket"])
        self.assertEqual(result["toolpacks"]["kept_copies"], [{"name": "acme-ticket", "why": company.say("company.copy.why.changed")}])
        self.assertTrue(any("acme-ticket" in line for line in result["toolpacks"]["lines"]))
        self.assertEqual(self.company_ledger(), ["acme-ticket"], "still named, so the next sync tells again")
        self.assertEqual(sorted(path.name for path in (self.root / ".harness" / "runtime" / "toolpack-backup").glob("*/skills/*")), pack_copies)

    def test_a_pack_copy_with_one_file_added_is_kept(self) -> None:
        pack_copies = self.old_pack_copies()
        (self.root / SKILLS / pack_copies[0] / "notes.md").write_text("mine\n", encoding="utf-8")
        result = toolpacks.sync_skills(self.root)
        self.assertEqual(result["removed"], pack_copies[1:])
        self.assertEqual([item["name"] for item in result["kept_copies"]], [pack_copies[0]])
        self.assertEqual(toolpacks.ledger(self.root)["packs"]["tracker"]["skills"], [pack_copies[0]])

    def test_a_copy_with_no_source_here_or_no_record_is_kept(self) -> None:
        place = self.old_company_copy()
        shutil.rmtree(self.kb / "company" / "skills" / "acme-ticket")
        mine = self.root / SKILLS / "acme-mine"
        mine.mkdir(parents=True)
        (mine / "SKILL.md").write_text(SKILL.format(name="acme-mine"), encoding="utf-8")
        unrecorded = self.root / SKILLS / "acme-other"  # the same as a company skill, but no ledger says the harness put it there
        shutil.copytree(self.kb / "company" / "skills", self.outside / "keep")
        (self.kb / "company" / "skills" / "acme-other").mkdir()
        (self.kb / "company" / "skills" / "acme-other" / "SKILL.md").write_text(SKILL.format(name="acme-other"), encoding="utf-8")
        shutil.copytree(self.kb / "company" / "skills" / "acme-other", unrecorded)
        result = company.sync(self.root)
        self.assertEqual(result["toolpacks"]["kept_copies"], [{"name": "acme-ticket", "why": company.say("company.copy.why.unproven")}])
        self.assertEqual(self.listed_here(), ["acme-mine", "acme-other", "acme-ticket"])
        self.assertTrue(place.is_dir())

    def test_a_link_is_not_followed_and_a_name_that_leaves_the_folder_is_not_touched(self) -> None:
        victim = self.outside / "victim"
        victim.mkdir()
        (victim / "SKILL.md").write_text(SKILL.format(name="acme-ticket"), encoding="utf-8")
        (self.root / SKILLS).mkdir(parents=True, exist_ok=True)
        os.symlink(str(victim), str(self.root / SKILLS / "acme-ticket"))  # a link in the place of the copy: its target is the same as the source, and still not ours to move
        (self.root / LEDGER).parent.mkdir(parents=True, exist_ok=True)
        (self.root / LEDGER).write_text(json.dumps({"skills": ["acme-ticket"], "instructions": []}), encoding="utf-8")
        book = toolpacks.ledger(self.root)
        book["packs"]["tracker"] = {"source": "x", "version": "1.0.0", "skills": ["../../../victim", "tracker-ticket", "/tmp"], "mcp": []}
        toolpacks._write_ledger(self.root, book)
        inner = self.root / SKILLS / "tracker-ticket"  # a real copy that holds a link inside
        shutil.copytree(self.pack / "skills" / "tracker-ticket", inner)
        os.symlink(str(victim), str(inner / "more"))
        before = snapshot(victim)
        result = toolpacks.sync_skills(self.root)
        self.assertEqual(result["removed"], [])
        self.assertTrue((self.root / SKILLS / "acme-ticket").is_symlink())
        self.assertTrue((inner / "more").is_symlink())
        self.assertEqual(snapshot(victim), before)
        self.assertEqual(sorted(item["name"] for item in result["kept_copies"]), sorted(["acme-ticket", "tracker-ticket", "../../../victim", "/tmp"]))
        self.assertFalse((self.root / ".harness" / "runtime" / "company-backup").exists())

    def test_the_harness_own_names_are_never_taken_back_whatever_a_ledger_says(self) -> None:
        (self.root / SKILLS / "harness-keep").mkdir(parents=True)
        (self.root / SKILLS / "harness-keep" / "SKILL.md").write_text(SKILL.format(name="harness-keep"), encoding="utf-8")
        (self.root / LEDGER).parent.mkdir(parents=True, exist_ok=True)
        (self.root / LEDGER).write_text(json.dumps({"skills": ["harness-keep"], "instructions": []}), encoding="utf-8")
        company.sync(self.root)
        self.assertEqual(self.listed_here(), ["harness-keep"])

    def test_a_name_no_longer_there_just_leaves_the_ledger(self) -> None:
        (self.root / LEDGER).parent.mkdir(parents=True, exist_ok=True)
        (self.root / LEDGER).write_text(json.dumps({"skills": ["acme-gone"], "instructions": []}), encoding="utf-8")
        result = company.sync(self.root)
        self.assertEqual((result["toolpacks"]["removed"], self.company_ledger()), ([], []))

    def test_a_second_run_changes_nothing(self) -> None:
        self.old_company_copy()
        self.old_pack_copies()
        changed = self.root / SKILLS / "acme-ticket" / "SKILL.md"
        company.sync(self.root)
        base = snapshot(self.root / ".harness" / "runtime"), snapshot(self.root / ".github"), snapshot(self.kb)
        again = company.sync(self.root)
        self.assertEqual(again["copied"], [])
        self.assertEqual(again["toolpacks"]["removed"], [])
        self.assertEqual((snapshot(self.root / ".harness" / "runtime"), snapshot(self.root / ".github"), snapshot(self.kb)), base)
        self.assertFalse(changed.exists())

    def test_a_kept_copy_run_twice_changes_nothing_either(self) -> None:
        place = self.old_company_copy()
        (place / "SKILL.md").write_text("changed\n", encoding="utf-8")
        company.sync(self.root)
        base = snapshot(self.root / ".harness" / "runtime"), snapshot(self.root / ".github")
        company.sync(self.root)
        self.assertEqual((snapshot(self.root / ".harness" / "runtime"), snapshot(self.root / ".github")), base)

    def test_diff_and_drift_say_a_sync_would_take_back_a_copy_that_is_the_same_and_not_one_that_differs(self) -> None:
        place = self.old_company_copy()
        self.assertIn({"path": ".github/skills/acme-ticket", "change": "remove"}, company.diff(self.root)["changes"])
        self.assertIn(".github/skills/acme-ticket", company.drift(self.root)["stale"])
        (place / "SKILL.md").write_text("changed\n", encoding="utf-8")
        self.assertEqual([row for row in company.diff(self.root)["changes"] if row["path"].startswith(".github/skills/")], [])

    def test_a_pack_copy_whose_pack_folder_is_gone_has_no_source_and_is_kept(self) -> None:
        pack_copies = self.old_pack_copies()
        book = toolpacks.ledger(self.root)
        book["paths"] = []  # the folder is no longer added here: nothing to compare with
        toolpacks._write_ledger(self.root, book)
        result = toolpacks.sync_skills(self.root)
        self.assertEqual(result["removed"], [])
        self.assertEqual(sorted(item["name"] for item in result["kept_copies"]), pack_copies)


if __name__ == "__main__":
    unittest.main()
