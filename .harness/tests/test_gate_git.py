"""Gate and `.git` (B10-A4, M4-10): an agent never writes a `.git` folder or a path a target repository refuses.

The target repositories are real `git init` repositories in a temporary folder.
"""

from __future__ import annotations

import json
import unittest
from typing import Optional

from support import HarnessTestCase, payload, pre_tool

from core import repo_paths
from support import GIT, make_repo


class FolderNameTests(unittest.TestCase):
    def test_every_spelling_of_a_git_folder_is_found(self) -> None:
        for path in (
            "/r/.git/config", "/r/.git", "/r/.GIT/HEAD", "C:/r/.git/hooks/pre-commit", "C:\\r\\.git\\config",
            "/r/.git./config", "/r/.git/../.git/x", "/r/GIT~1/config", "/r/.git::$INDEX_ALLOCATION/config", "/r/.git /config",
        ):
            with self.subTest(path):
                self.assertTrue(repo_paths.has_git_folder(path))

    def test_similar_names_are_not(self) -> None:
        for path in ("/r/.gitignore", "/r/.github/workflows/a.yml", "/r/.gitattributes", "/r/x.git/y", "/r/git/y", "/r/.gitmodules"):
            with self.subTest(path):
                self.assertFalse(repo_paths.has_git_folder(path))


@unittest.skipUnless(GIT, "git is not installed")
class GateGitTests(HarnessTestCase):
    session = "gate-git"

    def setUp(self) -> None:
        super().setUp()
        self.base = str(self.root.resolve())
        self.repos = self.root.resolve() / "source" / "repos"
        make_repo(self.repos / "repo_b", {"src/a.sql": "select 1;\n", ".github/workflows/ci.yml": "x\n"})
        make_repo(self.repos / "repo_a", {"a.sql": "select 9;\n"})
        self.override({"repos_root": str(self.repos)})

    def override(self, data: dict) -> None:
        (self.root / ".harness" / "policies" / "target.override.json").write_text(json.dumps(data), encoding="utf-8")

    def pre(self, tool: str, tool_input: dict, cwd: Optional[str] = None) -> dict:
        data = pre_tool(self.session, tool, tool_input)
        data["cwd"] = cwd or self.base
        return self.hook(data)

    def decision(self, output: dict) -> str:
        return output.get("permissionDecision", "")

    def reason(self, output: dict) -> str:
        return output["permissionDecisionReason"]

    def edit(self, path: str, cwd: Optional[str] = None) -> dict:
        return self.pre("create_file", {"filePath": path, "content": "x"}, cwd)

    def term(self, command: str, cwd: Optional[str] = None) -> dict:
        return self.pre("run_in_terminal", {"command": command, "explanation": "t", "isBackground": False}, cwd)

    def enter_task(self) -> None:
        self.hook(payload("UserPromptSubmit", self.session, prompt="work"))
        self.cli_json("task", "new", "job", "--kind", "dev", "--session-id", self.session)

    # --- edit tools -----------------------------------------------------------------------------

    def test_an_edit_tool_cannot_write_in_a_target_git_folder(self) -> None:
        for path in (
            f"{self.repos}/repo_b/.git/config", f"{self.repos}/repo_b/.git/hooks/pre-commit", f"{self.repos}/repo_a/.git/HEAD",
            f"{self.repos}/repo_b/.GIT/config", f"{self.repos}/repo_b/.git./config", f"{self.repos}/repo_b/GIT~1/config",
            f"{self.repos}/repo_b/.git::$INDEX_ALLOCATION/config", f"{self.repos}/repo_b/src/../.git/config",
        ):
            with self.subTest(path):
                output = self.edit(path)
                self.assertEqual(self.decision(output), "deny")
                self.assertIn(".git", self.reason(output))

    def test_a_relative_path_is_read_against_the_cwd(self) -> None:
        self.assertEqual(self.decision(self.edit(".git/config", cwd=f"{self.repos}/repo_b")), "deny")
        self.assertEqual(self.decision(self.edit("hooks/pre-commit", cwd=f"{self.repos}/repo_b/.git")), "deny")

    def test_a_session_with_a_task_gets_the_same_reason(self) -> None:
        self.assertEqual(self.decision(self.edit(f"{self.repos}/repo_b/.git/config")), "deny")
        self.enter_task()
        output = self.edit(f"{self.repos}/repo_b/.git/config")
        self.assertEqual(self.decision(output), "deny")
        self.assertIn("`.git` 文件夹", self.reason(output))  # the specific reason, not the one about the task folder

    def test_the_floor_needs_no_target_configuration(self) -> None:
        (self.root / ".harness" / "policies" / "target.override.json").unlink()
        self.assertEqual(self.decision(self.edit("/somewhere/else/.git/config")), "deny")
        self.assertEqual(self.decision(self.edit(f"{self.base}/.git/config")), "deny")

    def test_a_broken_target_policy_does_not_open_the_floor_or_break_the_gate(self) -> None:
        (self.root / ".harness" / "policies" / "target.override.json").write_text("{ not json", encoding="utf-8")
        self.assertEqual(self.decision(self.edit(f"{self.repos}/repo_b/.git/config")), "deny")
        # 1.7.38 (C13 F2b): turned over. A policy that cannot be read used to mean "no target repositories", and the working tree of a repository was open. The gate does not know where the targets are now, so a write into
        # a git repository other than this one is refused, with the file that is wrong; a path that is in no repository is as free as before.
        out = self.edit(f"{self.repos}/repo_b/src/a.sql")
        self.assertEqual(self.decision(out), "deny")
        self.assertIn("target.override.json", self.reason(out))
        self.assertEqual(self.edit(f"{self.repos}/not_a_repo.txt"), {})

    def test_the_working_tree_of_a_target_repository_is_written_by_promote_only(self) -> None:
        """A file of a target repository is never edited directly. The reason names the way that works."""
        for path in (
            f"{self.repos}/repo_b/src/a.sql", f"{self.repos}/repo_b/.gitignore", f"{self.repos}/repo_b/.github/workflows/ci.yml",
            f"{self.repos}/repo_b/.gitattributes", f"{self.repos}/repo_b/x.git/y", f"{self.repos}/REPO_B/new/file.sql",
        ):
            with self.subTest(path):
                output = self.edit(path)
                self.assertEqual(self.decision(output), "deny")
                self.assertIn("只能由 promote 写", self.reason(output))
        self.assertIn("task fetch", self.reason(self.edit(f"{self.repos}/repo_b/src/a.sql")))
        self.assertEqual(self.pre("read_file", {"filePath": f"{self.repos}/repo_b/src/a.sql"}), {})  # reading stays free
        self.assertEqual(self.edit(f"{self.repos}/not_a_repo.txt"), {})  # beside the repositories, not in one
        self.assertIn("harness-my-task", self.reason(self.edit(f"{self.repos}/repo_b/src/a.sql")))

    def test_terminal_writes_into_a_target_working_tree_are_denied(self) -> None:
        repo = f"{self.repos}/repo_b"
        for command in (
            f"echo x > {repo}/.gitignore", f"cp a {repo}/.github/x.yml", f"rm {repo}/src/a.sql.bak", f"sed -i '' 's/1/2/' {repo}/src/a.sql",
            f"mv {repo}/src/a.sql {repo}/src/b.sql", f"mkdir -p {repo}/new", f"printf x | tee {repo}/src/a.sql",
            f"python3 -c \"open('{repo}/src/a.sql','w').write('x')\"",
        ):
            with self.subTest(command):
                output = self.term(command)
                self.assertEqual(self.decision(output), "deny")
                self.assertIn("只能由 promote 写", self.reason(output))

    def test_a_terminal_write_by_a_relative_path_into_a_target_working_tree_is_denied(self) -> None:  # W8-08
        for command in (
            "echo x >> source/repos/repo_b/docs/x.md", "echo x >> ./source/repos/repo_b/docs/x.md", "sed -i '' 's/1/2/' source/repos/repo_b/src/a.sql",
            "mv source/repos/repo_b/src/a.sql source/repos/repo_b/src/c.sql", "echo x >> repo_b/src/a.sql",
        ):
            with self.subTest(command):
                output = self.term(command, cwd=command.endswith(" repo_b/src/a.sql") and str(self.repos) or None)
                self.assertEqual(self.decision(output), "deny")
                self.assertIn("只能由 promote 写", self.reason(output))
        self.assertEqual(self.term("cat source/repos/repo_b/src/a.sql"), {})  # a read stays free
        self.assertEqual(self.term("echo x >> source/repos/notes.md"), {})  # beside the repositories, not in one

    def test_reads_of_a_git_folder_are_not_blocked(self) -> None:
        self.assertEqual(self.pre("read_file", {"filePath": f"{self.repos}/repo_b/.git/config"}), {})

    # --- refused_paths --------------------------------------------------------------------------

    def test_refused_paths_of_a_repository_are_denied_for_an_edit_tool(self) -> None:
        self.override({"repos_root": str(self.repos), "repos": {"repo_b": {"refused_paths": [".git/**", ".github/workflows/**", "*.pem"]}}})
        output = self.edit(f"{self.repos}/repo_b/.github/workflows/ci.yml")
        self.assertEqual(self.decision(output), "deny")
        self.assertIn("repo_b/.github/workflows/ci.yml", self.reason(output))
        self.assertIn("refused_paths", self.reason(output))
        self.assertEqual(self.decision(self.edit(f"{self.repos}/repo_b/key.pem")), "deny")
        self.assertEqual(self.decision(self.edit(f"{self.repos}/REPO_B/.GITHUB/Workflows/ci.yml")), "deny")
        # another repository keeps its own list: there the path is refused as any other file of a working tree
        self.assertNotIn("refused_paths", self.reason(self.edit(f"{self.repos}/repo_a/.github/workflows/ci.yml")))

    def test_a_root_wide_refused_path_applies_to_every_repository(self) -> None:
        self.override({"repos_root": str(self.repos), "refused_paths": [".git/**", "secrets/**"]})
        for name in ("repo_b", "repo_a"):
            self.assertEqual(self.decision(self.edit(f"{self.repos}/{name}/secrets/a.txt")), "deny", name)

    # --- terminal -------------------------------------------------------------------------------

    def test_terminal_writes_into_a_git_folder_are_denied(self) -> None:
        repo = f"{self.repos}/repo_b"
        for command in (
            f"rm -rf {repo}/.git", f"rm {repo}/.git/index.lock", f"echo x > {repo}/.git/config", f"echo x >> .git/hooks/pre-commit",
            f"cp /tmp/hook {repo}/.git/hooks/pre-commit", f"mv {repo}/.git /tmp/g", f"sed -i 's/a/b/' {repo}/.git/config",
            f"printf x | tee {repo}/.git/HEAD", f"chmod +x {repo}/.git/hooks/pre-commit", f"touch .git/x", "rm -rf .GIT",
            f"cd {repo} && rm -rf .git", "Remove-Item -Recurse C:\\r\\.git", f"python3 -c \"open('{repo}/.git/config','w').write('x')\"",
            f"rm {repo}/.git./config", f"rm -rf {repo}/GIT~1",
        ):
            with self.subTest(command):
                output = self.term(command)
                self.assertEqual(self.decision(output), "deny")
                self.assertIn(".git", self.reason(output))

    def test_terminal_reads_and_normal_git_commands_are_not_this_rules_business(self) -> None:
        repo = f"{self.repos}/repo_b"
        for command in (
            f"cat {repo}/.git/config", f"ls {repo}/.git", f"git -C {repo} status", f"git -C {repo} log --oneline", f"git -C {repo} diff",
            f"cp {repo}/.git/config /tmp/c", f"cp {repo}/src/a.sql /tmp/a.sql", f"cat {repo}/src/a.sql", f"grep -rn select {repo}/src",
            f"rg 'rm -rf .git' {repo}/src", "git status", f"git -C {repo} show main:src/a.sql",
        ):
            with self.subTest(command):
                self.assertNotEqual(self.decision(self.term(command)), "deny")

    def test_terminal_writes_to_a_refused_path_are_denied(self) -> None:
        self.override({"repos_root": str(self.repos), "repos": {"repo_b": {"refused_paths": [".git/**", ".github/workflows/**"]}}})
        repo = f"{self.repos}/repo_b"
        self.assertEqual(self.decision(self.term(f"echo x > {repo}/.github/workflows/ci.yml")), "deny")
        self.assertEqual(self.decision(self.term(f"rm {repo}/.github/workflows/ci.yml")), "deny")
        self.assertIn("不许写的路径", self.reason(self.term(f"echo x > {repo}/.github/workflows/ci.yml")))
        self.assertNotEqual(self.decision(self.term(f"cat {repo}/.github/workflows/ci.yml")), "deny")

    def test_windows_spelling_of_a_target_path_in_a_command(self) -> None:
        self.assertEqual(self.decision(self.term("del C:\\repos\\repo_b\\.git\\index")), "deny")
        self.assertEqual(self.decision(self.term("echo x > C:\\repos\\repo_b\\.GIT\\config")), "deny")


if __name__ == "__main__":
    unittest.main()
