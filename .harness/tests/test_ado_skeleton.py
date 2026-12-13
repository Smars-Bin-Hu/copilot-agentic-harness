"""ado release-skeleton (smars-beta, ado 0.6.0-smars.5): a release definition as the files of a knowledge base's cicd/. A stand-in server answers."""

from __future__ import annotations

import copy
import json
import unittest

import test_ado_defview as view

OUT = ".workspace/sandbox/tasks/t/DEV/kb/cicd"


class Skeleton(view.AdoReleaseSteps):
    def setUp(self) -> None:
        super().setUp()
        self.kept = copy.deepcopy(view.DEFINITION)
        self.addCleanup(lambda: (view.DEFINITION.clear(), view.DEFINITION.update(self.kept)))
        self.folder = self.root / OUT / "orders-release"

    def run_it(self, out: str = OUT) -> str:
        done = self.ado("release-skeleton", "orders-release", "--out", out)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout

    def steps(self) -> list:
        return [json.loads(line) for line in (self.folder / "steps.jsonl").read_text(encoding="utf-8").splitlines()]

    def write_steps(self, rows: list) -> None:
        (self.folder / "steps.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")

    def test_what_the_definition_says(self) -> None:
        self.run_it()
        facts = json.loads((self.folder / "pipeline.json").read_text(encoding="utf-8"))
        self.assertEqual([(one["name"], one["steps"]) for one in facts["stages"]],
                         [("DEV", "own"), ("IST", "same as DEV"), ("QAT", "same as DEV"), ("PRD", "as DEV"), ("PRD-DR", "same as PRD"), ("Notify", "own"), ("Two jobs", "own")])
        self.assertEqual([(one["step"], one["is"]) for one in facts["stages"][3]["differs"]], [("Extract files", "changed"), ("Ask the owner", "added"), ("Run load sql", "off")])
        self.assertEqual((facts["variables"], facts["secrets"], facts["uses"]), (["SqlServer"], ["Key"], ["taskgroup:deploy-dacpac-group"]))
        self.assertEqual(facts["artifacts"], [{"alias": "_orders", "built_by": "orders-build", "branch": "main"}])
        rows = self.steps()
        self.assertEqual([(row["stage"], row["n"]) for row in rows], [("DEV", "1"), ("DEV", "2"), ("DEV", "3"), ("DEV", "4"), ("DEV", "5"), ("PRD", "3"), ("Notify", "1"), ("Two jobs", "1"), ("Two jobs", "1")])
        self.assertEqual(rows[0]["deploys"], ["_orders/drop.zip"])
        self.assertEqual(rows[2], {"stage": "DEV", "n": "3", "step": "Old copy", "off": True})
        self.assertEqual((rows[4]["when"], rows[4]["goes_on_after_an_error"]), ("always()", True))
        self.assertEqual([row["job"] for row in rows[-2:]], ["Prepare", "Deploy"])
        everything = "".join(path.read_text(encoding="utf-8") for path in (self.root / OUT).rglob("*") if path.is_file())
        self.assertNotIn("sql-dev-01", everything)  # a variable's value
        self.assertNotIn("Write-Host", everything)  # a script

    def test_again_it_keeps_what_was_written_and_marks_what_changed(self) -> None:
        self.run_it()
        rows = self.steps()
        rows[0].update(does="unpacks", rerun="yes", why="same folder", level="verified")
        rows[0].pop("deploys")  # it is no deployment: the reader took it out
        rows[4].update(does="loads", rerun="no", why="batches", level="verified", deploys=["db/sql/load_orders.sql"])
        self.write_steps(rows)
        (self.folder / "pipeline.md").write_text("# mine\n", encoding="utf-8")
        facts = json.loads((self.folder / "pipeline.json").read_text(encoding="utf-8"))
        facts["artifacts"][0]["packs"] = [{"file": "drop.zip", "from": ["orders-db/**"]}]
        (self.folder / "pipeline.json").write_text(json.dumps(facts), encoding="utf-8")
        index = self.root / OUT / "index.jsonl"
        index.write_text(index.read_text(encoding="utf-8").replace('"what": ""', '"what": "deploys the orders"'), encoding="utf-8")
        self.assertIn("0 new, 9 kept, 0 to read again, 0 gone", self.run_it())
        again = self.steps()
        self.assertEqual(again[0], rows[0])
        self.assertEqual(again[4]["deploys"], ["db/sql/load_orders.sql"])
        self.assertEqual((self.folder / "pipeline.md").read_text(encoding="utf-8"), "# mine\n")
        self.assertIn('"orders-db/**"', (self.folder / "pipeline.json").read_text(encoding="utf-8"))
        line = json.loads(index.read_text(encoding="utf-8"))
        self.assertEqual((line["what"], line["repos"]), ("deploys the orders", ["orders-db"]))

        view.DEFINITION["revision"] = 15
        for env in view.DEFINITION["environments"][:3]:
            tasks = env["deployPhases"][0]["workflowTasks"]
            tasks[4]["inputs"]["arguments"] = "--sql sql/load_all.sql"
            tasks.insert(0, {"taskId": "n", "version": "1", "name": "New first", "enabled": True, "inputs": {}})
        self.assertIn("1 to read again", self.run_it())
        after = {row["step"]: row for row in self.steps() if row["stage"] == "DEV"}
        self.assertEqual((after["Extract files"]["n"], after["Extract files"]["does"]), ("2", "unpacks"))  # moved, not changed
        self.assertNotIn("check", after["Extract files"])
        self.assertEqual(after["Run load sql"]["does"], "loads")
        self.assertIn("revision 15; it names _framework/run.py, sql/load_all.sql now", after["Run load sql"]["check"])
        self.run_it()  # the mark stays until somebody takes it out, although the snapshot is new
        self.assertIn("check", {row["step"]: row for row in self.steps()}["Run load sql"])

    def test_a_stage_that_runs_another_file_gets_its_own_line(self) -> None:
        view.DEFINITION["environments"][1]["deployPhases"][0]["workflowTasks"][4]["inputs"]["arguments"] = "--sql sql/only_here.sql"
        self.run_it()
        stages = {one["name"]: one for one in json.loads((self.folder / "pipeline.json").read_text(encoding="utf-8"))["stages"]}
        self.assertEqual((stages["IST"]["steps"], [one["is"] for one in stages["IST"]["differs"]]), ("as DEV", ["changed"]))
        self.assertEqual([row["deploys"] for row in self.steps() if row["stage"] == "IST"], [["sql/only_here.sql"]])

    def test_a_broken_file_is_not_written_over(self) -> None:
        self.run_it()
        (self.folder / "steps.jsonl").write_text("{oops\n", encoding="utf-8")
        done = self.ado("release-skeleton", "7", "--out", OUT)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("line 1 is not one JSON object", done.stderr)
        self.assertEqual((self.folder / "steps.jsonl").read_text(encoding="utf-8"), "{oops\n")

    def test_only_into_the_cicd_folder_of_a_task(self) -> None:
        for out in ("cicd", "knowledge-base/cicd", ".workspace/sandbox/tasks/t/DEV/kb", "../cicd", ".harness/cicd", ".workspace/sandbox/cicd"):
            done = self.ado("release-skeleton", "7", "--out", out)
            self.assertNotEqual(done.returncode, 0, out)
            self.assertIn("--out", done.stderr)


for name in [name for name in dir(view.AdoReleaseSteps) if name.startswith("test_")]:  # only its stand-in server and `ado`, not its tests
    setattr(Skeleton, name, None)
del name

if __name__ == "__main__":
    unittest.main()
