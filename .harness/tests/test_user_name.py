"""(doctor-split) The user's name from git's config files, with no git process; git is asked whenever the files alone cannot say."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import support  # noqa: F401 - the engine on sys.path

from core import user


class GitNameTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        self.home, self.root = self.base / "home", self.base / "repo"
        self.home.mkdir()
        (self.root / ".git").mkdir(parents=True)
        clean = {key: value for key, value in os.environ.items() if key not in user.GIT_ENV}
        patcher = mock.patch.dict(os.environ, {**clean, "HOME": str(self.home), "USERPROFILE": str(self.home)}, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def write(self, path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def test_the_repository_wins_over_the_global_file(self) -> None:
        self.write(self.home / ".gitconfig", "[user]\n\tname = Global Person\n")
        self.assertEqual(user.read_git_name(self.root), "Global Person")
        self.write(self.root / ".git" / "config", "[core]\n\tbare = false\n[user]\n\tname = Local Person\n")
        self.assertEqual(user.read_git_name(self.root), "Local Person")

    def test_the_last_value_counts_and_case_and_comments_are_read_as_git_does(self) -> None:
        self.write(self.home / ".gitconfig", "# mine\n[User]\n  Name = First\n; again\n[user]\nname=Second\n")
        self.assertEqual(user.read_git_name(self.root), "Second")

    def test_the_global_file_wins_over_the_xdg_file(self) -> None:
        self.write(self.home / ".config" / "git" / "config", "[user]\nname = Xdg\n")
        self.assertEqual(user.read_git_name(self.root), "Xdg")
        self.write(self.home / ".gitconfig", "[user]\nname = Home\n")
        self.assertEqual(user.read_git_name(self.root), "Home")

    def test_git_is_asked_when_the_files_cannot_say(self) -> None:
        cases = {
            "an include": "[include]\n\tpath = other\n[user]\nname = A\n",
            "an includeIf": '[includeIf "gitdir:~/work/"]\n\tpath = work\n[user]\nname = A\n',
            "a quoted value": '[user]\nname = "A B"\n',
            "an escape": "[user]\nname = A\\tB\n",
            "a comment after the value": "[user]\nname = A # me\n",
        }
        for what, text in cases.items():
            with self.subTest(what):
                self.write(self.home / ".gitconfig", text)
                self.assertIsNone(user.read_git_name(self.root))
        self.write(self.home / ".gitconfig", "[core]\n")
        self.assertIsNone(user.read_git_name(self.root))  # no name in either file: only git knows the system file
        self.write(self.home / ".gitconfig", "[user]\nname = A\n")
        with mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(self.base / "x")}):
            self.assertIsNone(user.read_git_name(self.root))
        (self.root / ".git").rmdir()
        self.write(self.root / ".git", "gitdir: ../elsewhere\n")  # a worktree
        self.assertIsNone(user.read_git_name(self.root))

    def test_git_is_asked_for_an_empty_name_a_worktree_config_and_a_folder_inside_a_repository(self) -> None:
        self.write(self.home / ".gitconfig", "[user]\nname = Global\n")
        self.write(self.root / ".git" / "config", "[user]\n\tname =\n")
        self.assertIsNone(user.read_git_name(self.root))  # git says the empty name
        self.write(self.root / ".git" / "config", "[extensions]\n\tworktreeConfig = true\n")
        self.assertIsNone(user.read_git_name(self.root))
        inner = self.root / "harness"
        inner.mkdir()
        self.assertIsNone(user.read_git_name(inner))  # git would read the repository above it

    def test_a_folder_that_is_no_repository_reads_the_global_file(self) -> None:
        self.write(self.home / ".gitconfig", "[user]\nname = A\n")
        plain = self.base / "plain"
        plain.mkdir()
        self.assertEqual(user.read_git_name(plain), "A")

    def test_git_name_starts_no_process_when_the_files_say_it_and_does_when_they_cannot(self) -> None:
        self.write(self.home / ".gitconfig", "[user]\nname = A\n")
        with mock.patch.object(subprocess, "run", side_effect=AssertionError("git started")):
            self.assertEqual(user.git_name(self.root), "A")
        self.write(self.home / ".gitconfig", '[user]\nname = "A"\n')
        with mock.patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "From Git\n", "")) as run:
            self.assertEqual(user.git_name(self.root), "From Git")
        run.assert_called_once()

    def test_the_answer_is_that_of_git(self) -> None:
        if subprocess.run(["git", "--version"], capture_output=True).returncode != 0:
            self.skipTest("no git")
        self.write(self.home / ".gitconfig", "[user]\n\tname = Same Person\n")
        self.write(self.root / ".git" / "config", "[user]\n\tname = Repo Person\n")
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)  # keeps the [user] section, adds what git needs
        done = subprocess.run(["git", "config", "user.name"], cwd=str(self.root), capture_output=True, text=True)
        self.assertEqual(user.read_git_name(self.root), done.stdout.strip())


if __name__ == "__main__":
    unittest.main()
