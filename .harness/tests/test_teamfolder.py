"""The team folder: its setting, this copy's own folder in it and the local state."""

from __future__ import annotations

import json
import unittest

from teamcase import TeamCase

from core import teamfolder


class TeamFolderTests(TeamCase):
    def test_the_name_of_the_own_folder(self) -> None:
        for given, kept in (("Alex Lee", "Alex-Lee"), ("_.-../Jo", "Jo"), ("张 伟", "张-伟"), ("...", "someone"), ("", "someone"), ("a" * 90, "a" * 40)):
            self.assertEqual(teamfolder.clean_name(given), kept, given)

    def test_the_own_folder_is_made_once_and_kept_when_the_name_changes(self) -> None:
        first = teamfolder.identity(self.root)
        self.assertEqual((first[0], len(first[1]), first[2]), ("Alex", 4, f"Alex-{first[1]}"))
        self.user_settings({"name": "Jo"})
        self.assertEqual(teamfolder.identity(self.root), first)

    def test_saving_keeps_what_else_the_person_set(self) -> None:
        teamfolder.remember(self.root, str(self.team))
        self.assertEqual(teamfolder.remembered(self.root), str(self.team))
        kept = json.loads((self.root / ".harness" / "policies" / "user.override.json").read_text(encoding="utf-8"))
        self.assertEqual(kept["name"], "Alex")
        teamfolder.remember(self.root, "")
        self.assertEqual(teamfolder.remembered(self.root), "")

    def test_what_is_refused(self) -> None:
        inside = self.root / "shared"
        inside.mkdir()
        for value, why in (("", ""), ("shared", "relative"), (str(self.team / "none"), "folder"), (str(inside), "inside"), (str(self.root), "inside"), (str(self.team), "")):
            self.assertEqual(teamfolder.refused(self.root, value), why, value)

    def test_a_broken_state_file_reads_as_empty(self) -> None:
        teamfolder.state_path(self.root).parent.mkdir(parents=True, exist_ok=True)
        teamfolder.state_path(self.root).write_text("[not", encoding="utf-8")
        self.assertEqual((teamfolder.read_state(self.root)["sent"], teamfolder.read_state(self.root)["error"]), ({}, ""))


if __name__ == "__main__":
    unittest.main()
