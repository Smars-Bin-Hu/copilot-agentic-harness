"""The pins of the `/ Skill` menu: a file of this computer, written only by a person, read by nobody else yet."""

from __future__ import annotations

import contextlib
import json
import subprocess
import sys
import unittest
from unittest import mock

import support
from taskcase import SessionCase

import cli
import doctor
from core import approval, skillpins

SKILL = "---\nname: {name}\ndescription: 'A skill for the pins. Use when a test pins it.'\ntype: unit\nspecificTo: generic\ntask-kind: dev\n---\n\n# {name}\n\n## Gotchas\n\n- None.\n"


class PinCase(SessionCase):
    def setUp(self) -> None:
        super().setUp()
        for name in ("generic-one", "generic-two", "generic-three"):
            folder = self.root / ".harness" / "skills" / name
            folder.mkdir(parents=True)
            (folder / "SKILL.md").write_text(SKILL.format(name=name), encoding="utf-8")

    def file(self):
        return skillpins.path(self.root)


class PinTests(PinCase):
    def test_no_file_pins_nothing_and_is_no_problem(self) -> None:
        self.assertEqual(skillpins.read(self.root), [])
        self.assertEqual(skillpins.problem(self.root), "")

    def test_a_written_list_keeps_its_order_and_leaves_no_temporary_file(self) -> None:
        skillpins.write(self.root, ["generic-two", "generic-one", "generic-two"])
        self.assertEqual(skillpins.read(self.root), ["generic-two", "generic-one"])
        self.assertEqual(json.loads(self.file().read_text(encoding="utf-8")), {"pins": ["generic-two", "generic-one"]})
        self.assertEqual(sorted(path.name for path in self.file().parent.glob("*skillpins*")), ["skillpins.override.json"])
        self.assertEqual(self.file().as_posix().split("/.harness/")[1], "policies/skillpins.override.json")

    def test_a_pin_stays_where_it_is_and_an_unpin_takes_it_out(self) -> None:
        self.assertEqual(skillpins.set_pin(self.root, "generic-two", True), ["generic-two"])
        self.assertEqual(skillpins.set_pin(self.root, "generic-one", True), ["generic-two", "generic-one"])
        self.assertEqual(skillpins.set_pin(self.root, "generic-two", True), ["generic-two", "generic-one"])
        self.assertEqual(skillpins.set_pin(self.root, "generic-two", False), ["generic-one"])
        self.assertEqual(skillpins.set_pin(self.root, "generic-gone", False), ["generic-one"])
        self.assertEqual(skillpins.read(self.root), ["generic-one"])

    def test_a_file_that_cannot_be_used_pins_nothing_and_says_why(self) -> None:
        bad = {
            "not json": "{ nope",
            "not an object": "[]",
            "pins is no list": '{"pins": "generic-one"}',
            "a name that is none": '{"pins": ["generic-one", "../x"]}',
            "a name that is no text": '{"pins": ["generic-one", 3]}',
            "too many": json.dumps({"pins": [f"s{number}" for number in range(skillpins.MAX_PINS + 1)]}),
            "too big": '{"pins": []}' + " " * skillpins.MAX_BYTES,
        }
        for why, text in bad.items():
            self.file().write_text(text, encoding="utf-8")
            self.assertEqual(skillpins.read(self.root), [], why)
            self.assertTrue(skillpins.problem(self.root), why)
        self.assertEqual(skillpins.set_pin(self.root, "generic-one", True), ["generic-one"])  # a pin over it makes it good again
        self.assertEqual(skillpins.problem(self.root), "")

    def test_a_list_that_is_not_names_is_not_written(self) -> None:
        for names in (["../x"], ["Upper"], [""], [f"s{n}" for n in range(skillpins.MAX_PINS + 1)]):
            with self.assertRaises(ValueError):
                skillpins.write(self.root, names)
        self.assertFalse(self.file().exists())

    def test_the_board_is_told_by_a_function_the_board_step_fills(self) -> None:
        self.assertFalse(skillpins.tell_board(self.root))  # not built: the notice with no task belongs to the board's step

    def test_the_file_is_ignored_by_git(self) -> None:
        ignore = (support.REPO / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertIn(".harness/policies/skillpins.override.json", ignore)


class CommandTests(PinCase):
    def person(self):
        """A person at a terminal, in this test's folder."""
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(approval, "terminal_person", return_value=True))
        stack.enter_context(mock.patch.dict("os.environ", {"HARNESS_ROOT": str(self.root)}))
        return stack

    def test_pin_and_unpin_write_the_file_for_a_person_and_say_what_is_pinned(self) -> None:
        with self.person():
            done = cli.pin_skill("generic-two", True)
            self.assertEqual((done["pinned"], done["board_told"]), (["generic-two"], False))
            self.assertIn("generic-two", done["next"])
            cli.pin_skill("generic-one", True)
            gone = cli.pin_skill("generic-two", False)
            self.assertEqual(gone["pinned"], ["generic-one"])
            self.assertIn("1", gone["next"])
            self.assertEqual(cli.pin_skill("generic-one", False)["pinned"], [])
        self.assertEqual(skillpins.read(self.root), [])

    def test_a_name_that_is_no_skill_is_not_pinned_and_a_pin_that_lost_its_skill_can_still_be_taken_out(self) -> None:
        with self.person():
            self.assertEqual(cli.pin_skill("generic-nowhere", True)["exit_code"], 1)
            self.assertEqual(cli.pin_skill("../etc", True)["exit_code"], 1)
            self.assertEqual(cli.pin_skill("../etc", False)["exit_code"], 1)
            self.assertFalse(self.file().exists())
            skillpins.write(self.root, ["generic-lost"])
            self.assertEqual(cli.pin_skill("generic-lost", False)["pinned"], [])

    def test_the_commands_are_for_a_person_and_an_agent_is_refused_before_anything_is_written(self) -> None:
        for word in ("pin", "unpin"):
            done = subprocess.run([sys.executable, str(support.CLI), "skill", word, "generic-one"], capture_output=True, text=True, env=self.env, stdin=subprocess.DEVNULL, check=False)
            self.assertEqual(done.returncode, 1, done.stdout)
            self.assertFalse(self.file().exists())
        with mock.patch.dict("os.environ", {"HARNESS_ROOT": str(self.root)}), mock.patch.object(approval, "terminal_person", return_value=False), self.assertRaises(approval.Refused):
            cli.pin_skill("generic-one", True)


class DoctorTests(PinCase):
    def lines(self, check) -> list:
        report = doctor.Report()
        check(report, self.root)
        return report.lines

    def test_a_pin_file_that_cannot_be_read_is_one_warning_and_a_good_one_says_nothing(self) -> None:
        self.assertEqual([line for line in self.lines(doctor.check_skills) if "skillpins" in line], [])
        skillpins.write(self.root, ["generic-one"])
        self.assertEqual([line for line in self.lines(doctor.check_skills) if "skillpins" in line], [])
        self.file().write_text("{ nope", encoding="utf-8")
        found = [line for line in self.lines(doctor.check_skills) if "skillpins" in line]
        self.assertEqual(len(found), 1)
        self.assertTrue(found[0].startswith("[WARN]"), found[0])

    def test_the_file_is_not_an_orphan_override(self) -> None:
        skillpins.write(self.root, ["generic-one"])
        lines = self.lines(doctor.check_overrides)
        self.assertFalse([line for line in lines if "skillpins" in line], lines)
        self.assertFalse([line for line in lines if line.startswith("[ERROR]")], lines)
        (self.file().parent / "nosuchpolicy.override.json").write_text("{}", encoding="utf-8")  # another override with no base is still an orphan
        self.assertTrue([line for line in self.lines(doctor.check_overrides) if line.startswith("[ERROR]") and "nosuchpolicy" in line])


if __name__ == "__main__":
    unittest.main()
