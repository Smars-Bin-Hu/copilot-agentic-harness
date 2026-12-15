"""ado 0.6.2 (1.9.40): every `--out` of the ado program writes only below the folder it runs in, never into a folder of the harness or a tool, and outside `.workspace`
only a new note file. The gate lets these commands run as reads, so the program is the check. The card's facts no longer read a word inside quotes as a fact."""

from __future__ import annotations

import json
import unittest

import test_ado_pipelines as pipelines
from support import REPO

from modules.task import cmdview

TYPE = REPO / ".harness" / "toolpacks" / "ado" / "types" / "azure-devops.json"


class OutTests(pipelines.AdoPipelineReads):
    """The stand-in Azure DevOps and the program of the pipeline reads; their own tests run in their file, not again here."""

    def refused(self, *arguments: str) -> str:
        done = self.ado(*arguments)
        self.assertEqual(done.returncode, 1, (arguments, done.stdout, done.stderr))
        self.assertIn("--out", done.stderr)
        return done.stderr

    def test_a_file_out_of_place_is_refused_before_anything_is_asked(self) -> None:
        (self.root / "README.md").write_text("mine\n", encoding="utf-8")
        (self.root / "kept.txt").write_text("mine\n", encoding="utf-8")
        for out in (".harness/policies/gate.json", ".github/copilot-instructions.md", ".git/config", ".claude/x.txt", ".vscode/settings.json", "README.md", "kept.txt",
                    "notes.sh", "web/package.json", "tools/requirements.txt", ".hidden/a.txt", "../outside.txt", "/tmp/ado-out-test.txt", "a/../.harness/x.txt"):
            for command in (("release-log", "52", "--env", "IST", "--task", "Deploy dacpac"), ("log", "44", "3")):
                with self.subTest(out=out, command=command[0]):
                    self.refused(*command, "--out", out)
        self.assertEqual(self.fake.seen, [], "nothing was asked of Azure DevOps")
        self.assertEqual((self.root / "README.md").read_text(encoding="utf-8"), "mine\n")
        self.assertFalse((self.root / ".harness" / "policies" / "gate.json").exists() and "Login" in (self.root / ".harness" / "policies" / "gate.json").read_text(encoding="utf-8"))
        self.assertFalse((self.root / "notes.sh").exists() or (self.root / ".hidden").exists())

    def test_a_folder_out_of_place_is_refused(self) -> None:
        for out in (".harness", ".harness/policies", ".github/skills", ".git", ".hidden", "..", "/tmp"):
            for command in (("release-why", "52"), ("why", "44"), ("attachments", "12")):
                with self.subTest(out=out, command=command[0]):
                    self.refused(*command, "--out", out)
        self.assertEqual(self.fake.seen, [])

    def test_the_task_folder_and_a_new_note_file_are_written(self) -> None:
        task = self.root / ".workspace" / "sandbox" / "tasks" / "t1" / "RUNS" / "ADO"
        self.assertIn("whole log", self.ok("release-why", "52", "--out", str(task)))
        self.assertEqual(len(list(task.glob("release-52-*.txt"))), 1)
        self.ok("release-log", "52", "--env", "IST", "--task", "Deploy dacpac", "--out", "notes/ist.log")
        self.assertIn("Login failed", (self.root / "notes" / "ist.log").read_text(encoding="utf-8"))
        self.refused("release-log", "52", "--env", "IST", "--task", "Deploy dacpac", "--out", "notes/ist.log")
        self.ok("release-log", "52", "--env", "IST", "--task", "Deploy dacpac", "--out", str(task / "again.log"))
        self.ok("release-log", "52", "--env", "IST", "--task", "Deploy dacpac", "--out", str(task / "again.log"))


for _name in [name for name in dir(pipelines.AdoPipelineReads) if name.startswith("test_")]:
    setattr(OutTests, _name, None)


class QuotedFactsTests(unittest.TestCase):
    def test_a_number_inside_quotes_is_no_fact(self) -> None:
        show = json.loads(TYPE.read_text(encoding="utf-8"))["show"]
        for line, want in (
            ('ado comment 12 --text "see run 9 and release 4"', {"item": "12"}),
            ("ado update 5 --title 'pipeline orders-ci is slow'", {"item": "5"}),
            ('ado comment 8 --text "it\'s run 4"', {"item": "8"}),
            ("ado run 44", {"run": "44"}),
            ("ado deploy 52 --env IST", {"release": "52"}),
            ("ado pipeline orders-ci", {"pipeline": "orders-ci"}),
            ('ado queue orders-ci --branch main --var NOTE="run 3"', {"pipeline": "orders-ci"}),
        ):
            with self.subTest(line):
                found = cmdview.facts(line, show)
                self.assertEqual({key: found[key] for key in ("item", "run", "release", "pipeline") if key in found}, want)


if __name__ == "__main__":
    unittest.main()
