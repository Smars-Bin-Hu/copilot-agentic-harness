"""ado release-skeleton (smars-beta, ado 0.6.0-smars.5): a release definition as the files of a knowledge base's cicd/. A stand-in server answers."""

from __future__ import annotations

import copy
import hashlib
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
        self.approve()

    def approve(self) -> None:
        """The task as it is once the person approved its plan."""
        task = self.root / ".workspace/sandbox/tasks/t"
        (task / ".task").mkdir(parents=True, exist_ok=True)
        (task / "PLAN.md").write_text("learn it\n", encoding="utf-8")
        digest = hashlib.sha256((task / "PLAN.md").read_bytes()).hexdigest()
        (task / ".task" / "task.json").write_text(json.dumps({"status": "open", "plan": {"approved_sha256": digest}}), encoding="utf-8")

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

    def filled(self) -> None:
        self.run_it()
        self.write_steps([row if row.get("off") else {**row, "does": "does " + row["step"], "rerun": "unknown", "level": "verified"} for row in self.steps()])

    def does(self) -> dict:
        return {(row["stage"], row["step"]): (row.get("does"), row.get("check")) for row in self.steps()}

    def test_what_was_written_goes_with_the_step(self) -> None:
        envs = view.DEFINITION["environments"]
        self.filled()
        envs[0]["name"] = "Dev 1"  # another name of the stage: the same steps
        self.assertIn("0 new", self.run_it())
        self.assertEqual(self.does()[("Dev 1", "Run load sql")], ("does Run load sql", None))
        sandbox = {**copy.deepcopy(envs[0]), "name": "Sandbox", "rank": 0, "id": 99}  # a stage in front: the others are told from it now
        envs.insert(0, sandbox)
        self.assertIn("0 new", self.run_it())
        self.assertEqual(self.does()[("Sandbox", "Extract files")], ("does Extract files", None))
        for env in envs[:4]:
            env["deployPhases"][0]["workflowTasks"][0]["name"] = "Unpack"
        self.run_it()
        does, check = self.does()[("Sandbox", "Unpack")]
        self.assertEqual(does, "does Extract files")
        self.assertIn("it was called Extract files", check)

    def test_a_second_job_and_a_step_off_and_on(self) -> None:
        self.filled()
        envs = view.DEFINITION["environments"][:3]
        for env in envs:
            env["deployPhases"].append({"name": "Second", "rank": 2, "phaseType": 1, "workflowTasks": [{"taskId": "x", "version": "1", "name": "More", "enabled": True, "inputs": {}}]})
            env["deployPhases"][0]["workflowTasks"][4]["enabled"] = False
        self.run_it()
        self.assertEqual(self.does()[("DEV", "Extract files")], ("does Extract files", None))
        self.assertEqual(self.does()[("DEV", "Run load sql")], ("does Run load sql", None))  # off: kept, nothing to read
        for env in envs:
            env["deployPhases"][0]["workflowTasks"][4]["enabled"] = True
        self.run_it()
        does, check = self.does()[("DEV", "Run load sql")]
        self.assertEqual(does, "does Run load sql")
        self.assertIn("changed by revision", check)

    def test_a_step_taken_out_gives_its_text_back(self) -> None:
        self.filled()
        for env in view.DEFINITION["environments"][:5]:
            env["deployPhases"][0]["workflowTasks"] = [task for task in env["deployPhases"][0]["workflowTasks"] if task["name"] != "Run load sql"]
        said = self.run_it()
        self.assertIn("1 gone", said)
        self.assertIn("does Run load sql", said)

    def test_a_line_nobody_wrote_into_follows_the_definition(self) -> None:
        self.run_it()
        for env in view.DEFINITION["environments"][:3]:
            env["deployPhases"][0]["workflowTasks"][4]["inputs"]["arguments"] = "--sql sql/other.sql"
        self.assertIn("0 to read again", self.run_it())
        self.assertEqual({row["step"]: row for row in self.steps() if row["stage"] == "DEV"}["Run load sql"]["deploys"], ["sql/other.sql"])

    def test_an_artifact_from_another_repository(self) -> None:
        source = {"alias": "_framework", "type": "Git", "definitionReference": {"definition": {"name": "tools-a"}}}
        view.DEFINITION["artifacts"].append(source)
        self.filled()
        facts = json.loads((self.folder / "pipeline.json").read_text(encoding="utf-8"))
        facts["artifacts"][-1]["repo"] = "tools-corrected"  # the name the repository has here: stays while the definition names the same source
        (self.folder / "pipeline.json").write_text(json.dumps(facts), encoding="utf-8")
        self.run_it()
        self.assertEqual(json.loads((self.folder / "pipeline.json").read_text(encoding="utf-8"))["artifacts"][-1]["repo"], "tools-corrected")
        self.write_steps([{**row, "runs": ["tools-corrected/run.py"]} if row.get("runs") else row for row in self.steps()])
        source["definitionReference"]["definition"]["name"] = "tools-b"
        self.run_it()
        self.assertEqual(json.loads((self.folder / "pipeline.json").read_text(encoding="utf-8"))["artifacts"][-1]["repo"], "tools-b")
        self.assertIn("the artifact from tools-corrected is from tools-b now", self.does()[("DEV", "Run load sql")][1])

    def packed(self) -> dict:
        path = self.folder / "pipeline.json"
        facts = json.loads(path.read_text(encoding="utf-8"))
        facts["artifacts"][0].update(packs=[{"file": "drop.zip", "from": ["orders-db/**"]}], level="verified")
        path.write_text(json.dumps(facts), encoding="utf-8")
        return facts["artifacts"][0]

    def artifact(self) -> dict:
        return json.loads((self.folder / "pipeline.json").read_text(encoding="utf-8"))["artifacts"][0]

    def test_packs_go_with_the_artifact(self) -> None:
        self.filled()
        self.packed()
        art = view.DEFINITION["artifacts"][0]
        art["alias"] = "_orders2"
        self.run_it()
        self.assertEqual((self.artifact()["alias"], self.artifact()["packs"][0]["from"], self.artifact().get("check")), ("_orders2", ["orders-db/**"], None))
        snapshot = OUT + "/_snapshots/orders-release.json"
        art["definitionReference"]["definition"]["name"] = "orders-build-v2"
        self.assertIn("artifact _orders2: from orders-build -> orders-build-v2", self.ado("release-steps", "7", "--since", snapshot).stdout)
        self.run_it()
        self.assertEqual((self.artifact()["packs"][0]["from"], self.artifact()["check"]), (["orders-db/**"], "it was from orders-build"))
        self.run_it()
        self.assertEqual(self.artifact()["check"], "it was from orders-build")

    def test_names_of_variable_groups_that_cannot_be_read(self) -> None:
        view.DEFINITION["variableGroups"] = [4711]  # the stand-in has no such group
        done = self.ado("release-skeleton", "7", "--out", OUT)
        self.assertIn("nothing was written", done.stderr)
        self.assertFalse(self.folder.exists())

    def test_no_password_of_an_address_and_no_file_of_a_step_that_is_off(self) -> None:
        for env in view.DEFINITION["environments"][:3]:
            env["deployPhases"][0]["workflowTasks"][4]["inputs"]["arguments"] = "--get https://svc:Pa55w0rd@host.example/a/data.zip"
        self.run_it()
        steps = {row["step"]: row for row in self.steps() if row["stage"] == "DEV"}
        self.assertEqual(steps["Run load sql"]["deploys"], ["https://host.example/a/data.zip"])
        self.assertEqual(steps["Deploy database"]["deploys"], ["orders.dacpac"])  # smoke.sql is in a step of the task group that is off

    def test_a_step_that_names_no_file_is_not_known(self) -> None:
        self.run_it()
        self.assertEqual({row["step"]: row for row in self.steps()}["Ask the owner"]["deploys"], "unknown")

    def test_a_path_corrected_before_anything_else_stays(self) -> None:
        self.run_it()
        rows = self.steps()
        rows[0]["deploys"] = ["orders-db/sql/mine.sql"]
        self.write_steps(rows)
        self.run_it()
        self.assertEqual(self.steps()[0]["deploys"], ["orders-db/sql/mine.sql"])

    def test_two_steps_just_alike_and_one_is_taken_out(self) -> None:
        for env in view.DEFINITION["environments"][:3]:
            tasks = env["deployPhases"][0]["workflowTasks"]
            tasks.insert(1, copy.deepcopy(tasks[0]))
        self.run_it()
        self.write_steps([{**row, "does": f"number {row['n']}"} for row in self.steps()])
        for env in view.DEFINITION["environments"][:3]:
            env["deployPhases"][0]["workflowTasks"].pop(0)
        self.run_it()
        self.assertIn("just like it", self.does()[("DEV", "Extract files")][1])

    def test_other_sources_are_no_repositories(self) -> None:
        kinds = {"GitHub": {"repo": "shop"}, "PackageManagement": {"source": "acme/shop"}, "Build": {"built_by": "acme/shop"}}
        for kind, said in kinds.items():
            view.DEFINITION["artifacts"] = [{"alias": "_a", "type": kind, "definitionReference": {"definition": {"name": "acme/shop"}}}]
            self.run_it()
            self.assertEqual(json.loads((self.folder / "pipeline.json").read_text(encoding="utf-8"))["artifacts"], [{"alias": "_a", **said}])

    def test_the_folder_stays_with_its_definition(self) -> None:
        self.filled()
        view.DEFINITION["name"] = "Orders, the new name"
        self.assertEqual(self.ado("release-skeleton", "7", "--out", OUT).returncode, 0)
        index = [json.loads(line) for line in (self.root / OUT / "index.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([(row["pipeline"], row["definition"]) for row in index], [("orders-release", 7)])
        (self.root / OUT / "index.jsonl").write_text(json.dumps({"pipeline": "ORDERS-release", "definition": 70}) + "\n", encoding="utf-8")  # another definition has the name, in other case
        view.DEFINITION["name"] = "orders-release"
        self.assertIn("orders-release-7\n", self.run_it())

    def test_a_link_out_of_the_folder_stops_before_anything_is_written(self) -> None:
        self.run_it()
        before = (self.folder / "pipeline.json").read_text(encoding="utf-8")
        outside = self.root / ".workspace" / "state.json"
        outside.write_text("{}", encoding="utf-8")
        snapshot = self.root / OUT / "_snapshots" / "orders-release.json"
        snapshot.unlink()
        try:
            snapshot.symlink_to(outside)
        except OSError:
            self.skipTest("no links here")
        view.DEFINITION["revision"] = 99
        done = self.ado("release-skeleton", "7", "--out", OUT)
        self.assertIn("nothing was written", done.stderr)
        self.assertEqual((outside.read_text(encoding="utf-8"), (self.folder / "pipeline.json").read_text(encoding="utf-8")), ("{}", before))

    def test_nothing_is_written_before_the_plan_is_approved(self) -> None:
        task = self.root / ".workspace/sandbox/tasks/t"
        def refused() -> None:
            done = self.ado("release-skeleton", "7", "--out", OUT)
            self.assertNotEqual(done.returncode, 0)
            self.assertIn("not approved", done.stderr)
            self.assertFalse((self.root / OUT).exists())
        (task / "PLAN.md").write_text("another plan\n", encoding="utf-8")  # changed after the approval
        refused()
        (task / "PLAN.md").unlink()
        refused()
        (task / ".task" / "task.json").unlink()  # no task at all
        refused()
        self.approve()
        self.run_it()

    def test_only_into_the_cicd_folder_of_a_task(self) -> None:
        for out in ("cicd", "knowledge-base/cicd", ".workspace/sandbox/tasks/t/DEV/kb", "../cicd", ".harness/cicd", ".workspace/sandbox/cicd", ".workspace/DEV/cicd", ".workspace/sandbox/tasks/t/IST/DEV/cicd"):
            done = self.ado("release-skeleton", "7", "--out", out)
            self.assertNotEqual(done.returncode, 0, out)
            self.assertIn("--out", done.stderr)


for name in [name for name in dir(view.AdoReleaseSteps) if name.startswith("test_")]:  # only its stand-in server and `ado`, not its tests
    setattr(Skeleton, name, None)
del name

if __name__ == "__main__":
    unittest.main()
