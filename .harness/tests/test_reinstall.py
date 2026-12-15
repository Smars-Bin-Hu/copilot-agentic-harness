"""`harness reinstall` (1.5.8): what an older copy holds that only this machine has goes over to the new one; nothing is overwritten."""

from __future__ import annotations

import json
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from support import GIT, HarnessTestCase, make_repo, run_git

from core import reinstall, tasks
from modules.task import superhome, superjournal
from core.reinstall import ReinstallError

TASK = f"{tasks.TASKS_DIR}/job1"
STANDARDS = ".harness/standards/code-standards.md"
KB_INSTRUCTIONS = ".github/instructions/knowledgebase.instructions.md"


def put(root: Path, relative: str, text: str = "x\n") -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class ReinstallCase(HarnessTestCase):
    """`self.root` is the new copy; `self.old` is an older one with a task, a report, runtime files, an override and a knowledge base."""

    def setUp(self) -> None:
        super().setUp()
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.old = Path(holder.name) / "old-harness"
        self.old.mkdir()
        (self.old / ".harness").mkdir()
        (self.old / ".harness" / "registry.json").write_text(json.dumps({"schema_version": 1, "version": "1.5.0"}), encoding="utf-8")
        put(self.old, f"{TASK}/TASK.md", "task\n")
        put(self.old, f"{TASK}/.task/task.json", json.dumps({"task": TASK, "name": "job1", "status": "open", "round": 1, "tier": "light"}))
        put(self.old, ".workspace/reports/tasks/job1/report.md", "report\n")
        put(self.old, ".workspace/goals/g1/GOAL.md", "goal\n")
        put(self.old, ".harness/runtime/state/vscode/s1.json", "{}")
        put(self.old, ".harness/runtime/logs/vscode/s1.jsonl", "{}\n")
        put(self.old, ".harness/runtime/kbmap/repo_a.json", '{"schema_version": 1}')
        put(self.old, ".harness/runtime/capture/vscode/raw.json", "code")
        put(self.old, ".harness/runtime/board-serve.json", '{"port": 8765, "pid": 1}')
        put(self.old, ".harness/policies/user.override.json", '{"language": "zh"}')
        put(self.old, "knowledge-base/README.md", "# kb\n")
        put(self.old, "knowledge-base/toolkit/audit.md", "audit\n")

    def dry(self):
        return reinstall.run(self.root, str(self.old))

    def apply(self, **extra):
        return reinstall.run(self.root, str(self.old), apply=True, interactive=True, **extra)

    def exists(self, relative: str) -> bool:
        return (self.root / relative).exists()


class WhatGoesOver(ReinstallCase):
    def test_everything_of_the_person_goes_over(self) -> None:
        result = self.apply()
        for relative in (f"{TASK}/TASK.md", f"{TASK}/.task/task.json", ".workspace/reports/tasks/job1/report.md", ".workspace/goals/g1/GOAL.md",
                         ".harness/runtime/state/vscode/s1.json", ".harness/runtime/logs/vscode/s1.jsonl", ".harness/runtime/kbmap/repo_a.json",
                         ".harness/policies/user.override.json", "knowledge-base/toolkit/audit.md"):
            self.assertTrue(self.exists(relative), relative)
        self.assertEqual(result["failed"], [])
        self.assertEqual(result["copied"]["tasks"], ["job1"])
        self.assertTrue((self.old / "knowledge-base/toolkit/audit.md").exists(), "the old copy is not changed")

    def test_the_ca_bundle_goes_with_the_env_that_names_it(self) -> None:
        from core import launchenv

        put(self.old, ".harness/.env", f"{launchenv.BUNDLE_KEY}={launchenv.BUNDLE.as_posix()}\n")
        put(self.old, launchenv.BUNDLE.as_posix(), "-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----\n")
        self.apply()
        self.assertEqual(launchenv.bundle_path(self.root), self.root / launchenv.BUNDLE, "named inside the new copy")

    def test_debug_capture_and_the_old_server_port_stay_behind(self) -> None:
        self.apply()
        self.assertFalse(self.exists(".harness/runtime/capture"))
        self.assertFalse(self.exists(".harness/runtime/board-serve.json"))

    def test_a_dry_run_writes_nothing(self) -> None:
        result = self.dry()
        self.assertIn("job1", result["would_copy"]["tasks"])
        self.assertIn("runtime", result["would_copy"])
        self.assertFalse(self.exists(tasks.TASKS_DIR + "/job1"))
        self.assertFalse(self.exists(".harness/runtime"))
        self.assertFalse(self.exists(".harness/policies/user.override.json"))

    def test_a_knowledge_base_with_its_own_git_goes_with_it(self) -> None:
        if GIT is None:
            self.skipTest("no git")
        run_git(self.old / "knowledge-base", "init", "-q")
        self.apply()
        self.assertTrue(self.exists("knowledge-base/.git"))

    def test_the_task_state_of_a_copied_task_reads(self) -> None:
        checked = self.apply(check=lambda names: reinstall.check_tasks(self.root, names))["checked"]
        self.assertEqual(checked, {"tasks_copied": 1, "tasks_unreadable": []})


class NothingIsOverwritten(ReinstallCase):
    def test_what_is_here_already_is_skipped_and_listed(self) -> None:
        put(self.root, f"{TASK}/TASK.md", "new task\n")
        put(self.root, ".harness/policies/user.override.json", '{"language": "en"}')
        put(self.root, ".harness/runtime/state/vscode/s1.json", '{"new": true}')
        result = self.apply()
        self.assertEqual((self.root / TASK / "TASK.md").read_text(encoding="utf-8"), "new task\n")
        self.assertEqual(json.loads(self.exists(".harness/policies/user.override.json") and (self.root / ".harness/policies/user.override.json").read_text(encoding="utf-8")), {"language": "en"})
        self.assertEqual(json.loads((self.root / ".harness/runtime/state/vscode/s1.json").read_text(encoding="utf-8")), {"new": True})
        skipped = {item["what"] for item in result["skipped"]}
        self.assertTrue({"tasks/job1", "policies/user.override.json", "runtime/state"} <= skipped, skipped)
        self.assertTrue(self.exists(".harness/runtime/logs/vscode/s1.jsonl"), "the rest still goes over")

    def test_a_runtime_file_that_differs_only_in_case_is_not_written_over(self) -> None:
        """1.6.109: what is here is one listing, not a look per file. On a disk that does not tell case apart, `S1.jsonl` would be `s1.jsonl`."""
        put(self.root, ".harness/runtime/logs/vscode/S1.jsonl", "mine\n")
        put(self.old, ".harness/runtime/logs/vscode/s2.jsonl", "{}\n")
        result = self.apply()
        self.assertEqual((self.root / ".harness/runtime/logs/vscode/S1.jsonl").read_text(encoding="utf-8"), "mine\n")
        self.assertTrue(self.exists(".harness/runtime/logs/vscode/s2.jsonl"))
        self.assertIn("runtime/logs", {item["what"] for item in result["skipped"]})

    def test_the_files_of_a_folder_come_from_its_listing(self) -> None:
        """1.6.109: an old copy of many files took minutes on a work computer that checks each file it is asked about; the knowledge base (its .git too) was counted for nothing."""
        put(self.old, ".harness/runtime/kbmap/deep/a/b.json", "{}")
        put(self.old, ".harness/runtime/kbmap/.gitkeep", "")
        listed = [path.relative_to(self.old / ".harness/runtime/kbmap").as_posix() for path in reinstall.files_under(self.old / ".harness/runtime/kbmap")]
        self.assertEqual(listed, ["deep/a/b.json", "repo_a.json"])
        self.assertEqual(reinstall.files_under(self.old / "missing"), [])
        put(self.old, "knowledge-base/.git/objects/ab/cdef", "x")
        with unittest.mock.patch.object(reinstall, "files_under", wraps=reinstall.files_under) as walked:
            self.dry()
        self.assertNotIn(self.old / "knowledge-base", [call.args[0] for call in walked.call_args_list])

    def test_files_that_cannot_be_copied_are_counted_and_the_first_named_and_the_rest_go_over(self) -> None:
        """1.6.109: a folder copy said each failed file in one message, a wall of red text on the page; and one bad runtime file stopped the others."""
        for number in range(25):
            put(self.old, f".harness/runtime/logs/vscode/bad{number:02d}.jsonl", "{}\n")
        real = reinstall.shutil.copy2

        def copy(source, target, *args, **kwargs):
            if Path(source).name.startswith("bad"):
                raise PermissionError(13, "Permission denied", str(source))
            return real(source, target, *args, **kwargs)

        with unittest.mock.patch.object(reinstall.shutil, "copy2", side_effect=copy):
            result = self.apply()
        (failed,) = result["failed"]
        self.assertEqual((failed["what"], failed["why"], len(failed["files"]), failed["more"]), ("runtime/logs", reinstall.say("reinstall.why.some_files", count=25), reinstall.FAILED_FILES_SHOWN, 5))
        self.assertEqual(failed["files"][0], {"path": "vscode/bad00.jsonl", "why": "Permission denied"})
        self.assertTrue(self.exists(".harness/runtime/logs/vscode/s1.jsonl"), "the good file of the same folder went over")

    def test_a_folder_copy_that_failed_says_its_files_short(self) -> None:
        step = {"group": "tasks", "name": "job1", "src": self.old / TASK}
        error = reinstall.shutil.Error([(str(self.old / TASK / "notes.md"), str(self.root / TASK / "notes.md"), f"[Errno 13] Permission denied: '{self.old / TASK / 'notes.md'}'")])
        self.assertEqual(reinstall.failure(step, error), {"what": "tasks/job1", "why": reinstall.say("reinstall.why.some_files", count=1), "files": [{"path": "notes.md", "why": "Permission denied"}], "more": 0})
        self.assertEqual(reinstall.failure(step, OSError("disk full")), {"what": "tasks/job1", "why": "disk full"})
        self.assertEqual(reinstall.short_why("[WinError 5] Access is denied: 'C:\\a\\b.json'"), "Access is denied")

    def test_on_windows_every_copy_goes_through_the_long_path_prefix(self) -> None:
        """1.6.109: SNAPSHOT files of a task were "No such file or directory" on Windows, though they were there: the old copy, renamed longer, put them past 260 characters."""
        seen = []
        with unittest.mock.patch.object(reinstall, "long_path", side_effect=lambda path: seen.append(str(path)) or str(path)):
            self.apply()
        old = self.old.resolve()
        self.assertIn(str(old / TASK), seen)  # a task folder, copied whole
        self.assertIn(str(old / ".harness/runtime/logs/vscode/s1.jsonl"), seen)  # a runtime file, one by one
        self.assertIn(str(old / ".harness/runtime/logs"), seen)  # and listed
        from core import paths
        self.assertEqual(paths.long_path("C:\\old\\.workspace\\x\\..\\y.sql", windows=True), "\\\\?\\C:\\old\\.workspace\\y.sql")
        self.assertEqual(paths.long_path("\\\\host\\share\\a", windows=True), "\\\\?\\UNC\\host\\share\\a")
        self.assertEqual(paths.short_path(paths.long_path("C:\\a\\b", windows=True)), "C:\\a\\b")
        self.assertEqual(paths.long_path("/a/b", windows=False), "/a/b")

    def test_a_second_run_copies_nothing_new(self) -> None:
        self.apply()
        again = self.apply()
        self.assertEqual(again["copied"], {})
        self.assertTrue(again["skipped"])

    def test_a_knowledge_base_with_content_is_not_merged(self) -> None:
        put(self.root, "knowledge-base/README.md", "# mine\n")
        put(self.root, "knowledge-base/domains/d/domain.yaml", "x\n")
        result = self.apply()
        self.assertFalse(self.exists("knowledge-base/toolkit/audit.md"))
        self.assertIn("knowledge-base", {item["what"] for item in result["skipped"]})

    def test_the_shipped_empty_knowledge_base_is_replaced(self) -> None:
        put(self.root, "knowledge-base/README.md", "# shipped\n")
        self.apply()
        self.assertEqual((self.root / "knowledge-base/README.md").read_text(encoding="utf-8"), "# kb\n")


@unittest.skipIf(GIT is None, "no git")
class SuperHome(ReinstallCase):
    """The home of the super agent (`.workspace/super/`) goes over file by file, as `runtime/` does."""

    HOME = ".workspace/super"
    FILES = ("INSTRUCTIONS.md", "memory/fact-0001.md", "memory/names.json", "skills/wrap/SKILL.md", "skills/wrap/steps.json", "loops.json", "settings.json")

    def make_old_home(self) -> None:
        for rel in self.FILES:
            self.assertTrue(superhome.write_text(self.old, rel, f"old {rel}\n" if rel.endswith(".md") else json.dumps({"from": rel}) + "\n").ok, rel)
        self.assertTrue(superjournal.append(self.old, "turn", turn="t1"))
        (self.old / self.HOME / ".gitkeep").write_text("", encoding="utf-8")
        self.assertTrue(superhome.write_text(self.old, "home.json", json.dumps({"format": 1, "born": "2026-10-01", "made_by": "1.5.0"})).ok)

    def test_an_old_copy_with_no_home_is_skipped_without_a_word(self) -> None:
        result = self.apply()
        self.assertNotIn("super", result["copied"])
        self.assertFalse([item for item in result["skipped"] if item["what"].startswith("super")])
        self.assertFalse(self.exists(self.HOME))

    def test_a_dry_run_lists_the_group_and_writes_nothing(self) -> None:
        self.make_old_home()
        result = self.dry()
        self.assertIn("super", result["would_copy"])
        self.assertIn(reinstall.say("reinstall.runtime.files", folder="journal", count=1), result["would_copy"]["super"])
        self.assertFalse(self.exists(self.HOME))

    def test_rules_memory_skills_loops_journal_and_settings_go_over_and_born_stays(self) -> None:
        self.make_old_home()
        result = self.apply()
        self.assertEqual(result["failed"], [])
        for rel in self.FILES:
            self.assertEqual((self.root / self.HOME / rel).read_bytes(), (self.old / self.HOME / rel).read_bytes(), rel)
        journal = list((self.root / self.HOME / "journal").glob("*.jsonl"))
        self.assertEqual(len(journal), 1)
        self.assertEqual(json.loads((self.root / self.HOME / "home.json").read_text(encoding="utf-8"))["born"], "2026-10-01")
        self.assertFalse(self.exists(f"{self.HOME}/.gitkeep"), ".gitkeep is not carried")
        self.assertEqual(superhome.status(self.root)["state"], "ok")
        self.assertEqual(superhome.changes(self.root), {"adopted": False, "items": []}, "the record of the old home came with its runtime")

    def test_a_file_of_the_same_name_here_is_kept_and_listed_and_a_second_run_copies_nothing(self) -> None:
        self.make_old_home()
        put(self.root, f"{self.HOME}/INSTRUCTIONS.md", "mine\n")
        first = self.apply()
        self.assertEqual((self.root / self.HOME / "INSTRUCTIONS.md").read_text(encoding="utf-8"), "mine\n")
        self.assertIn("super/INSTRUCTIONS.md", {item["what"] for item in first["skipped"]})
        self.assertTrue(self.exists(f"{self.HOME}/loops.json"), "the rest still goes over")
        before = sorted(path.relative_to(self.root).as_posix() for path in (self.root / self.HOME).rglob("*") if path.is_file())
        second = self.apply()
        self.assertNotIn("super", second["copied"])
        self.assertEqual(sorted(path.relative_to(self.root).as_posix() for path in (self.root / self.HOME).rglob("*") if path.is_file()), before)
        self.assertEqual((self.root / self.HOME / "INSTRUCTIONS.md").read_text(encoding="utf-8"), "mine\n")

    def test_a_file_that_differs_only_in_case_is_not_written_over(self) -> None:
        self.make_old_home()
        put(self.root, f"{self.HOME}/instructions.md", "mine\n")
        result = self.apply()
        self.assertEqual((self.root / self.HOME / "instructions.md").read_text(encoding="utf-8"), "mine\n")
        self.assertIn("super/INSTRUCTIONS.md", {item["what"] for item in result["skipped"]})


class CompanyFiles(ReinstallCase):
    """Shipped files the company changed come over only when git in the old copy says it changed them."""

    def setUp(self) -> None:
        super().setUp()
        for root in (self.old, self.root):
            put(root, STANDARDS, "shipped\n")
            put(root, KB_INSTRUCTIONS, "shipped\n")
            run_git(root, "init", "-q")
            run_git(root, "add", "-A")
            run_git(root, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "shipped", "--no-gpg-sign")

    def test_a_file_the_company_changed_comes_over(self) -> None:
        put(self.old, STANDARDS, "company rules\n")
        self.apply()
        self.assertEqual((self.root / STANDARDS).read_text(encoding="utf-8"), "company rules\n")
        self.assertEqual((self.root / KB_INSTRUCTIONS).read_text(encoding="utf-8"), "shipped\n")

    def test_a_shipped_file_the_old_copy_left_alone_is_not_taken(self) -> None:
        put(self.root, STANDARDS, "newer shipped\n")
        run_git(self.root, "add", "-A")
        run_git(self.root, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "newer", "--no-gpg-sign")
        self.apply()
        self.assertEqual((self.root / STANDARDS).read_text(encoding="utf-8"), "newer shipped\n")

    def test_a_file_changed_in_both_is_skipped(self) -> None:
        put(self.old, STANDARDS, "company rules\n")
        put(self.root, STANDARDS, "edited here too\n")
        result = self.apply()
        self.assertEqual((self.root / STANDARDS).read_text(encoding="utf-8"), "edited here too\n")
        self.assertIn(STANDARDS, {item["what"] for item in result["skipped"]})

    def test_a_domain_skill_comes_over_and_another_changed_file_is_only_listed(self) -> None:
        put(self.old, ".github/skills/domain-sales-report/SKILL.md", "skill\n")
        put(self.old, "AGENTS.md", "changed\n")
        result = self.apply()
        self.assertTrue(self.exists(".github/skills/domain-sales-report/SKILL.md"))
        self.assertFalse(self.exists("AGENTS.md"))
        self.assertIn("AGENTS.md", result["changed_in_old_not_copied"])
        self.assertNotIn(".github/skills/domain-sales-report/SKILL.md", result["changed_in_old_not_copied"])


    def test_the_skills_that_start_with_the_prefix_of_the_company_do_not_come_over_since_2_0(self) -> None:
        """2.0: a company skill is kept in the knowledge base and read there: an old copy of it in `.github/skills/` is not carried to the new copy."""
        put(self.old, ".harness/policies/user.override.json", '{"language": "zh", "skill_prefix": "acme"}')
        put(self.old, ".github/skills/acme-jira-update/SKILL.md", "skill\n")
        put(self.old, ".github/skills/vendor-tool/SKILL.md", "skill\n")
        put(self.old, ".github/skills/domain-sales-report/SKILL.md", "skill\n")
        self.apply()
        self.assertFalse(self.exists(".github/skills/acme-jira-update/SKILL.md"))
        self.assertFalse(self.exists(".github/skills/vendor-tool/SKILL.md"), "a name with no prefix of ours is not carried")
        self.assertTrue(self.exists(".github/skills/domain-sales-report/SKILL.md"), "a domain skill still comes over")

    def test_without_a_prefix_only_the_domain_skills_come_over(self) -> None:
        put(self.old, ".github/skills/acme-jira-update/SKILL.md", "skill\n")
        self.apply()
        self.assertFalse(self.exists(".github/skills/acme-jira-update/SKILL.md"))


class Refusals(ReinstallCase):
    def refuses(self, raw: str, **kwargs) -> str:
        with self.assertRaises(ReinstallError) as caught:
            reinstall.run(self.root, raw, **kwargs)
        return str(caught.exception)

    def test_the_path_must_be_absolute_and_a_harness(self) -> None:
        self.refuses("old-harness")
        self.refuses("")
        self.refuses(str(self.old.parent / "nowhere"))

    def test_this_copy_and_its_neighbours_in_the_tree_are_refused(self) -> None:
        self.refuses(str(self.root))
        self.refuses(str(self.root.parent))
        self.refuses(str(self.root / ".harness"))

    def test_an_old_copy_newer_than_this_one_is_refused(self) -> None:
        (self.old / ".harness" / "registry.json").write_text(json.dumps({"schema_version": 1, "version": "99.0.0"}), encoding="utf-8")
        self.refuses(str(self.old))

    def test_apply_is_for_a_person_at_a_terminal(self) -> None:
        self.refuses(str(self.old), apply=True, interactive=False)
        self.assertFalse(self.exists(tasks.TASKS_DIR + "/job1"))

    def test_the_command_line_does_not_copy_without_a_terminal(self) -> None:
        completed = self.cli("reinstall", "--from", str(self.old), "--apply")
        self.assertNotEqual(completed.returncode, 0)
        self.assertFalse(self.exists(tasks.TASKS_DIR + "/job1"))

    def test_the_command_line_dry_run_lists_json(self) -> None:
        completed = self.cli("reinstall", "--from", str(self.old))
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("job1", json.loads(completed.stdout)["would_copy"]["tasks"])


if __name__ == "__main__":
    unittest.main()
