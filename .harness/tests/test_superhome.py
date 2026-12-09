"""The home of the super agent (`modules/task/superhome.py`): made on first write, the zones, the format, the settings and what changed outside."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import support  # noqa: F401 - puts the engine on the path
from support import HarnessTestCase, run_git

from modules.task import superhome

HOME = ".workspace/super"


def home_file(root: Path, rel: str) -> Path:
    return root / HOME / rel


DEFAULTS = {"stop_summary": False, "staff_stopped": True, "staff_req": True, "staff_plan": True, "staff_promote": True, "staff_accept": True, "staff_confirm": False}  # staff mode off; in it every kind of wait is read but a held command

class HomeCase(HarnessTestCase):
    def put(self, rel: str, text: str = "x\n") -> superhome.Outcome:
        return superhome.write_text(self.root, rel, text)

    def listing(self) -> list:
        return sorted(p.relative_to(self.root / HOME).as_posix() for p in (self.root / HOME).rglob("*") if p.is_file())


class FirstWriteTests(HomeCase):
    def test_a_new_copy_has_only_gitkeep_and_nothing_is_made_by_a_read(self) -> None:
        shipped = Path(support.REPO) / HOME
        self.assertEqual(sorted(p.name for p in shipped.iterdir()), [".gitkeep"])
        self.assertEqual(superhome.read_text(self.root, "INSTRUCTIONS.md").problem, "missing")
        self.assertEqual(superhome.settings(self.root), DEFAULTS)
        self.assertEqual(superhome.changes(self.root), {"adopted": False, "items": []})
        self.assertFalse((self.root / HOME).exists())

    def test_the_first_write_makes_home_json_and_the_readme_and_nothing_else(self) -> None:
        self.assertTrue(self.put("INSTRUCTIONS.md", "- [R1] short\n").ok)
        self.assertEqual(self.listing(), ["INSTRUCTIONS.md", "README.md", "home.json"])
        info = json.loads(home_file(self.root, "home.json").read_text(encoding="utf-8"))
        self.assertEqual(set(info), {"format", "born", "made_by"})
        self.assertEqual((info["format"], info["made_by"]), (1, json.loads((self.root / ".harness/registry.json").read_text(encoding="utf-8"))["version"]))
        self.assertRegex(info["born"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertIn("super agent", home_file(self.root, "README.md").read_text(encoding="utf-8").lower())

    def test_the_readme_follows_the_language_setting_and_is_never_overwritten(self) -> None:
        with mock.patch.object(superhome.messages, "language", return_value="en"):
            self.put("INSTRUCTIONS.md")
        self.assertIn("Home of the super agent", home_file(self.root, "README.md").read_text(encoding="utf-8"))
        home_file(self.root, "README.md").write_text("mine\n", encoding="utf-8")
        self.put("memory/fact-0001.md")
        self.assertEqual(home_file(self.root, "README.md").read_text(encoding="utf-8"), "mine\n")

    def test_nothing_in_the_files_the_code_makes_holds_a_path_or_a_machine(self) -> None:
        self.put("INSTRUCTIONS.md")
        for rel in ("home.json", "README.md"):
            text = home_file(self.root, rel).read_text(encoding="utf-8")
            self.assertNotIn(str(self.root), text)
            self.assertNotIn("/Users/", text)

    def test_git_shows_nothing_of_the_home(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            repo = Path(folder)
            run_git(repo, "init", "-q")
            (repo / ".gitignore").write_text((Path(support.REPO) / ".gitignore").read_text(encoding="utf-8"), encoding="utf-8")
            (repo / HOME).mkdir(parents=True)
            (repo / HOME / ".gitkeep").write_text("", encoding="utf-8")
            run_git(repo, "add", "-A")
            run_git(repo, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "base")
            superhome.write_text(repo, "INSTRUCTIONS.md", "x\n")
            superhome.write_text(repo, "memory/fact-0001.md", "x\n")
            self.assertTrue((repo / HOME / "home.json").is_file())
            self.assertEqual(run_git(repo, "status", "--porcelain").strip(), "")


class WriteTests(HomeCase):
    def test_a_file_over_its_limit_is_refused_and_not_written(self) -> None:
        result = self.put("memory/fact-0001.md", "x" * (superhome.limit_of("memory/fact-0001.md") + 1))
        self.assertEqual(tuple(result), (False, "big"))
        self.assertFalse((self.root / HOME).exists())

    def test_a_path_outside_the_home_or_through_a_link_is_refused(self) -> None:
        for rel in ("../x.md", "/etc/x", "a/../b", "", "C:/x", "a//b"):
            with self.subTest(rel):
                self.assertEqual(self.put(rel).why, "outside")
        self.put("INSTRUCTIONS.md")
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        os.symlink(str(elsewhere), str(self.root / HOME / "memory"))
        self.assertEqual(self.put("memory/fact-0001.md").why, "link")
        self.assertEqual(superhome.read_text(self.root, "memory/fact-0001.md").problem, "link")
        self.assertEqual(list(elsewhere.iterdir()), [])

    def test_a_file_that_cannot_be_read_is_that_file_being_bad(self) -> None:
        self.put("INSTRUCTIONS.md", "ok\n")
        self.put("memory/names.json", "{}\n")
        home_file(self.root, "memory/names.json").write_text("{not json", encoding="utf-8")
        home_file(self.root, "INSTRUCTIONS.md").write_bytes(b"\xff\xfe\x00bad")
        self.assertEqual(superhome.read_json(self.root, "memory/names.json"), (None, "bad"))
        self.assertEqual(superhome.read_text(self.root, "INSTRUCTIONS.md"), (None, "bad"))
        home_file(self.root, "loops.json").write_text("x" * (superhome.limit_of("loops.json") + 1), encoding="utf-8")
        self.assertEqual(superhome.read_json(self.root, "loops.json"), (None, "big"))
        self.assertEqual(superhome.read_text(self.root, "orders.md").problem, "missing")

    def test_two_threads_writing_at_once_leave_valid_files(self) -> None:
        errors = []

        def work(number: int) -> None:
            for step in range(15):
                outcome = superhome.write_json(self.root, "loops.json", {"by": number, "step": step})
                other = superhome.write_json(self.root, f"memory/names.json", {"by": number, "step": step})
                if not (outcome.ok and other.ok):
                    errors.append((outcome, other))
                superhome.set_setting(self.root, "stop_summary", step % 2 == 0)

        threads = [threading.Thread(target=work, args=(n,)) for n in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        for rel in ("loops.json", "memory/names.json", "settings.json", "home.json"):
            self.assertIsInstance(json.loads(home_file(self.root, rel).read_text(encoding="utf-8")), dict, rel)
        record = json.loads((self.root / ".harness/runtime/super-home.json").read_text(encoding="utf-8"))
        self.assertTrue({"loops.json", "memory/names.json", "settings.json", "home.json"} <= set(record["files"]))
        self.assertEqual([p for p in self.listing() if ".tmp-" in p], [])

    def test_a_delete_keeps_the_last_version_in_runtime(self) -> None:
        self.put("INSTRUCTIONS.md", "keep me\n")
        self.assertTrue(superhome.delete(self.root, "INSTRUCTIONS.md").ok)
        self.assertFalse(home_file(self.root, "INSTRUCTIONS.md").exists())
        self.assertEqual(superhome.last_written(self.root, "INSTRUCTIONS.md"), "keep me\n")


class ZoneTests(unittest.TestCase):
    def test_the_free_zone_and_the_rest(self) -> None:
        free = ("INSTRUCTIONS.md", "memory/fact-0007.md", "skills/weekly/SKILL.md", "skills/send-dev/template.md", "skills/a/b/SKILL.md")
        code = ("MEMORY.md", "home.json", "settings.json", "README.md", "memory/names.json", "memory/archive/fact-0007.md", "memory/sub/fact-1.md",
                "skills/weekly/steps.json", "skills/SKILL.md", "journal/2026-11-29.jsonl", "loops.json", "orders.md", "instructions.md", "memory/Fact-1.md")
        for rel in free:
            self.assertEqual(superhome.zone(rel), "free", rel)
        for rel in code:
            self.assertEqual(superhome.zone(rel), "code", rel)
        for rel in ("", "/a", "../a", "a/../b", "a//b", ".", "C:/a", None):
            self.assertEqual(superhome.zone(rel), "outside", repr(rel))
        self.assertEqual(superhome.zone("skills\\weekly\\SKILL.md"), "free")


class FormatTests(HomeCase):
    def test_an_older_format_is_migrated_in_order_with_the_old_file_kept(self) -> None:
        self.put("INSTRUCTIONS.md")
        self.put("loops.json", '{"old": true}\n')
        born = json.loads(home_file(self.root, "home.json").read_text(encoding="utf-8"))["born"]

        def to_two(home: Path) -> None:
            (home / "loops.json").write_text('{"new": true}\n', encoding="utf-8")

        def to_three(home: Path) -> None:
            (home / "settings.json").write_text('{"stop_summary": true}\n', encoding="utf-8")

        with mock.patch.object(superhome, "FORMAT", 3), mock.patch.dict(superhome.MIGRATIONS, {1: (("loops.json",), to_two), 2: ((), to_three)}):
            self.assertEqual(superhome.status(self.root)["state"], "old")
            self.assertEqual(superhome.read_json(self.root, "loops.json").value, {"new": True})
            info = json.loads(home_file(self.root, "home.json").read_text(encoding="utf-8"))
            self.assertEqual((info["format"], info["born"]), (3, born))
            self.assertEqual(superhome.setting(self.root, "stop_summary"), True)
        kept = home_file(self.root, "memory/archive/format-1-loops.json")
        self.assertEqual(json.loads(kept.read_text(encoding="utf-8")), {"old": True})
        self.assertEqual(superhome.changes(self.root)["items"], [])  # the migration is the code's own write

    def test_a_format_with_no_migration_is_not_used(self) -> None:
        self.put("INSTRUCTIONS.md")
        with mock.patch.object(superhome, "FORMAT", 2):
            self.assertEqual(self.put("memory/fact-0001.md").why, "migrate")
            self.assertEqual(superhome.read_text(self.root, "INSTRUCTIONS.md").problem, "migrate")

    def test_a_newer_format_is_neither_read_nor_written_and_the_caller_is_told(self) -> None:
        self.put("INSTRUCTIONS.md", "mine\n")
        home_file(self.root, "home.json").write_text(json.dumps({"format": 9, "born": "2026-01-01", "made_by": "9.0.0"}), encoding="utf-8")
        before = {rel: home_file(self.root, rel).read_bytes() for rel in self.listing()}
        self.assertEqual(superhome.status(self.root)["state"], "newer")
        self.assertEqual(superhome.read_text(self.root, "INSTRUCTIONS.md"), (None, "newer"))
        self.assertEqual(tuple(self.put("INSTRUCTIONS.md", "other\n")), (False, "newer"))
        self.assertEqual(tuple(superhome.delete(self.root, "INSTRUCTIONS.md")), (False, "newer"))
        self.assertEqual(tuple(superhome.set_setting(self.root, "stop_summary", True)), (False, "newer"))
        self.assertEqual(superhome.changes(self.root)["blocked"], "newer")
        self.assertEqual({rel: home_file(self.root, rel).read_bytes() for rel in self.listing()}, before)

    def test_an_unreadable_home_json_stops_the_home_and_is_not_overwritten(self) -> None:
        self.put("INSTRUCTIONS.md")
        home_file(self.root, "home.json").write_text("{nope", encoding="utf-8")
        self.assertEqual(self.put("INSTRUCTIONS.md").why, "bad")
        self.assertEqual(home_file(self.root, "home.json").read_text(encoding="utf-8"), "{nope")


class SettingsTests(HomeCase):
    def test_a_switch_defaults_off_and_keeps_what_was_set(self) -> None:
        self.assertFalse(superhome.setting(self.root, "stop_summary"))
        self.assertTrue(superhome.set_setting(self.root, "stop_summary", True).ok)
        self.assertTrue(superhome.setting(self.root, "stop_summary"))
        self.assertTrue(superhome.set_setting(self.root, "stop_summary", False).ok)
        self.assertFalse(superhome.setting(self.root, "stop_summary"))

    def test_an_unknown_switch_or_a_value_that_is_not_a_flag_is_refused(self) -> None:
        self.assertFalse(superhome.set_setting(self.root, "daily_credits", True).ok)
        self.assertFalse(superhome.set_setting(self.root, "stop_summary", "yes").ok)
        self.assertFalse((self.root / HOME).exists())

    def test_a_bad_settings_file_gives_the_defaults(self) -> None:
        self.put("INSTRUCTIONS.md")
        home_file(self.root, "settings.json").write_text('{"stop_summary": "yes"}', encoding="utf-8")
        self.assertEqual(superhome.settings(self.root), DEFAULTS)
        home_file(self.root, "settings.json").write_text("[1", encoding="utf-8")
        self.assertEqual(superhome.settings(self.root), DEFAULTS)


class OutsideChangeTests(HomeCase):
    def setUp(self) -> None:
        super().setUp()
        self.put("INSTRUCTIONS.md", "- [R1] first\n")
        self.put("memory/fact-0001.md", "a fact\n")
        self.put("memory/names.json", '{"login": "t1"}\n')
        self.put("skills/wrap/SKILL.md", "wrap up\n")
        self.put("skills/wrap/steps.json", '["a"]\n')
        self.put("settings.json", "{}\n")

    def items(self) -> dict:
        return {item["path"]: item for item in superhome.changes(self.root)["items"]}

    def test_what_the_code_wrote_is_no_change(self) -> None:
        self.assertEqual(superhome.changes(self.root), {"adopted": False, "items": []})

    def test_a_free_zone_file_changed_outside_is_reported_with_its_old_content(self) -> None:
        home_file(self.root, "INSTRUCTIONS.md").write_text("- [R1] first\n- [R2] sneaked\n", encoding="utf-8")
        found = self.items()
        self.assertEqual(list(found), ["INSTRUCTIONS.md"])
        self.assertEqual((found["INSTRUCTIONS.md"]["kind"], found["INSTRUCTIONS.md"]["what"]), ("free", "changed"))
        self.assertEqual(found["INSTRUCTIONS.md"]["old"], "- [R1] first\n")
        self.assertEqual(superhome.last_written(self.root, "INSTRUCTIONS.md"), "- [R1] first\n")
        self.assertTrue(self.put("INSTRUCTIONS.md", superhome.last_written(self.root, "INSTRUCTIONS.md")).ok)  # the restore is a normal write
        self.assertEqual(self.items(), {})

    def test_a_new_and_a_gone_free_file_are_reported(self) -> None:
        home_file(self.root, "memory/fact-0002.md").write_text("new\n", encoding="utf-8")
        home_file(self.root, "memory/fact-0001.md").unlink()
        found = self.items()
        self.assertEqual((found["memory/fact-0002.md"]["what"], found["memory/fact-0002.md"]["old"]), ("new", None))
        self.assertEqual((found["memory/fact-0001.md"]["what"], found["memory/fact-0001.md"]["old"]), ("gone", "a fact\n"))

    def test_the_names_and_the_steps_changed_outside_are_acts_and_the_rest_is_other(self) -> None:
        home_file(self.root, "memory/names.json").write_text('{"login": "t2"}\n', encoding="utf-8")
        home_file(self.root, "skills/wrap/steps.json").write_text('["a", "b"]\n', encoding="utf-8")
        home_file(self.root, "settings.json").write_text('{"stop_summary": true}\n', encoding="utf-8")
        found = self.items()
        self.assertEqual({path: item["kind"] for path, item in found.items()}, {"memory/names.json": "acts", "skills/wrap/steps.json": "acts", "settings.json": "other"})
        self.assertIsNone(found["memory/names.json"]["old"])

    def test_acts_are_found_whatever_the_case_of_the_name(self) -> None:
        self.assertTrue(superhome.acts("Memory/Names.JSON"))
        self.assertTrue(superhome.acts("skills/x/STEPS.json"))
        self.assertFalse(superhome.acts("skills/steps.json"))

    def test_the_journal_and_the_archive_are_not_fingerprinted(self) -> None:
        for rel in ("journal/2026-11-29.jsonl", "memory/archive/old.md"):
            home_file(self.root, rel).parent.mkdir(parents=True, exist_ok=True)
            home_file(self.root, rel).write_text("x\n", encoding="utf-8")
        self.assertEqual(self.items(), {})

    def test_accept_takes_the_present_state_as_known(self) -> None:
        home_file(self.root, "INSTRUCTIONS.md").write_text("by hand\n", encoding="utf-8")
        self.assertTrue(self.items())
        self.assertTrue(superhome.accept(self.root).ok)
        self.assertEqual(self.items(), {})
        self.assertEqual(superhome.last_written(self.root, "INSTRUCTIONS.md"), "by hand\n")

    def test_a_home_with_no_record_is_adopted_and_what_it_holds_is_taken_as_it_is(self) -> None:
        (self.root / ".harness/runtime/super-home.json").unlink()
        self.assertEqual(superhome.changes(self.root), {"adopted": True, "items": []})
        self.put("memory/fact-0003.md", "after\n")  # a write must not hide that the home came from elsewhere
        found = superhome.changes(self.root)
        self.assertEqual((found["adopted"], found["items"]), (True, []))
        self.assertEqual(superhome.last_written(self.root, "INSTRUCTIONS.md"), "- [R1] first\n")
        superhome.accept(self.root)
        self.assertEqual(superhome.changes(self.root), {"adopted": False, "items": []})

    def test_a_copied_in_home_with_no_home_json_is_adopted_by_the_first_write(self) -> None:
        other = self.root / "second"
        (other / HOME / "memory").mkdir(parents=True)
        (other / HOME / "INSTRUCTIONS.md").write_text("brought\n", encoding="utf-8")
        (other / ".harness").mkdir()
        self.assertEqual(superhome.changes(other), {"adopted": True, "items": []})
        self.assertTrue(superhome.write_text(other, "memory/fact-0001.md", "x\n").ok)
        self.assertTrue(superhome.changes(other)["adopted"])
        self.assertEqual(superhome.last_written(other, "INSTRUCTIONS.md"), "brought\n")


class StaffTests(HomeCase):
    def test_a_kind_is_read_only_with_staff_mode_and_its_own_switch_on(self) -> None:
        self.put("INSTRUCTIONS.md")
        self.assertFalse(superhome.staff(self.root, "stopped"))  # staff mode is off
        self.assertTrue(superhome.set_setting(self.root, "stop_summary", True).ok)
        self.assertEqual([kind for kind in superhome.STAFF if superhome.staff(self.root, kind)], ["stopped", "req", "plan", "promote", "accept"])  # a held command is off until the person turns it on
        self.assertTrue(superhome.set_setting(self.root, "staff_confirm", True).ok)
        self.assertTrue(superhome.set_setting(self.root, "staff_plan", False).ok)
        self.assertTrue(superhome.staff(self.root, "confirm"))
        self.assertFalse(superhome.staff(self.root, "plan"))
        self.assertFalse(superhome.staff(self.root, "asking"))  # an agent's own question is never read: it has no switch
        self.assertTrue(superhome.set_setting(self.root, "stop_summary", False).ok)
        self.assertFalse(superhome.staff(self.root, "confirm"))

    def test_a_settings_file_of_before_keeps_its_one_switch(self) -> None:
        self.put("INSTRUCTIONS.md")
        home_file(self.root, "settings.json").write_text('{"stop_summary": true}', encoding="utf-8")
        self.assertTrue(superhome.staff(self.root, "stopped"))
        self.assertTrue(superhome.staff(self.root, "req"))


if __name__ == "__main__":
    unittest.main()
