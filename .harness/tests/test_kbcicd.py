"""`cicd/` in the knowledge base (smars-beta): `harness kb cicd` and the form that `kb check` checks."""

from __future__ import annotations

import json
import os
import shutil
import unittest
from unittest import mock

from support import HarnessTestCase, make_repo

from core import kbcicd, kbreads, kbstd
from core.events import HookEvent

CARD = "# shop-release\n\nDeploys the shop.\n\n## When you change something\n\n- A table: nothing.\n\n## Traps\n\n- #3 commits batch by batch.\n"
DOMAIN = "schema_version: 1\ndomain: {name}\ndescription: d\nsources: []\nentry_points: []\n"


def lines(rows: list) -> str:
    return "".join(json.dumps(row) + "\n" for row in rows)


class CicdCase(HarnessTestCase):
    def setUp(self) -> None:
        super().setUp()
        english = mock.patch.dict(os.environ, {"HARNESS_LANGUAGE": "en"})
        english.start()
        self.addCleanup(english.stop)
        repos = self.root / "repos"
        make_repo(repos / "shop_db", {"Shop/Tables/orders.sql": "t", "Shop/Tables/customers.sql": "t", "Shop/Procs/load orders.sql": "p", "jobs/nightly.sql": "j", "docs/a.md": "x"})
        make_repo(repos / "tools", {"run.py": "r", "sql/load.sql": "l", "sql/deep/more.sql": "m"})
        (self.root / ".harness" / "policies").mkdir(parents=True, exist_ok=True)
        (self.root / ".harness" / "policies" / "target.override.json").write_text(json.dumps({"repos_root": str(repos)}), encoding="utf-8")
        self.kb = self.root / "knowledge-base"
        self.domain("orders", [("table:Shop.dbo.orders", "Shop/Tables/orders.sql"), ("sp:Shop.dbo.load_orders", "Shop/Procs/load orders.sql")])
        self.domain("sales", [("table:Shop.dbo.customers", "Shop/Tables/customers.sql")])
        self.folder = self.kb / "cicd"
        self.pipe = self.folder / "shop-release"
        self.pipe.mkdir(parents=True)
        (self.folder / "_snapshots").mkdir()
        self.line = {"pipeline": "shop-release", "what": "deploys the shop", "kind": "classic release", "definition": 7, "revision": 3, "repos": ["shop_db", "tools"], "stages": ["DEV", "IST", "PRD", "DR"], "card": "shop-release/pipeline.md"}
        self.facts = {"definition": 7, "revision": 3, "artifacts": [{"alias": "_shop", "built_by": "shop-ci", "packs": [{"file": "drop/Shop.dacpac", "from": ["shop_db/Shop/**"]}]}, {"alias": "_tools", "repo": "tools"}],
                      "stages": [{"name": "DEV", "starts": "now", "steps": "own"}, {"name": "IST", "starts": "after DEV", "steps": "same as DEV"},
                                 {"name": "PRD", "starts": "after IST", "steps": "as DEV", "differs": [{"n": "2", "step": "Back up", "is": "added"}, {"n": "3", "step": "Run load", "is": "off"}, {"n": "2", "step": "Make jobs", "is": "gone"}, {"n": "4", "step": "Report", "is": "on"}]},
                                 {"name": "DR", "starts": "after PRD", "steps": "same as PRD"}], "uses": ["taskgroup:dacpac"], "variables": [], "secrets": ["Key"]}
        filled = {"does": "x", "rerun": "unknown", "level": "inferred", "evidence": "its name"}
        self.steps = [{"stage": "DEV", "n": "1", "step": "Publish", **filled, "deploys": ["_shop/drop/Shop.dacpac"], "group": "taskgroup:dacpac"},
                      {"stage": "DEV", "n": "2", "step": "Make jobs", **filled, "deploys": ["shop_db/jobs/*.sql"]},
                      {"stage": "DEV", "n": "3", "step": "Run load", **filled, "rerun": "no", "why": "batches", "runs": ["_tools/run.py"], "deploys": ["tools/sql/"], "more": "pipeline.md#traps"},
                      {"stage": "DEV", "n": "4", "step": "Report", "off": True, "does": "z"},
                      {"stage": "PRD", "n": "2", "step": "Back up", **filled}]
        self.shared = [{"id": "taskgroup:dacpac", "what": "publishes", "used_by": ["shop-release"]}]
        self.shot = {"definition": 7, "revision": 3, "stages": {"DEV": {"steps": self.taken("1Publish", "2Make jobs", "3Run load", "4Report-")}, "IST": {"steps": self.taken("1Publish", "2Make jobs", "3Run load", "4Report-")},
                                                                  "PRD": {"steps": self.taken("1Publish", "2Back up", "3Run load-", "4Report")}, "DR": {"steps": self.taken("1Publish", "2Back up", "3Run load-", "4Report")}}}
        self.card = CARD
        self.write()

    @staticmethod
    def taken(*names: str) -> list:
        return [{"n": name[0], "job": "J", "name": name[1:].rstrip("-"), "on": not name.endswith("-"), "mark": "a"} for name in names]

    def domain(self, name: str, objects: list) -> None:
        folder = self.kb / "domains" / name
        (folder / "objects").mkdir(parents=True)
        (folder / "domain.yaml").write_text(DOMAIN.format(name=name), encoding="utf-8")
        (folder / "architecture.md").write_text("# a\n", encoding="utf-8")
        (folder / "objects" / "all.md").write_text("# all\n" + "".join(f"\n## {ident}\n\ntext\n" for ident, _path in objects), encoding="utf-8")
        (folder / "objects" / "index.jsonl").write_text(lines([{"id": ident, "type": "x", "repo": "shop_db", "sources": [{"path": path, "sha": ""}], "card": f"objects/all.md#{ident}", "level": "verified"} for ident, path in objects]), encoding="utf-8")

    def write(self) -> None:
        for path, text in ((self.folder / "index.jsonl", lines([self.line])), (self.folder / "shared.jsonl", lines(self.shared)), (self.pipe / "pipeline.json", json.dumps(self.facts)),
                           (self.pipe / "steps.jsonl", lines(self.steps)), (self.folder / "_snapshots" / "shop-release.json", json.dumps(self.shot)), (self.pipe / "pipeline.md", self.card)):
            path.write_text(text, encoding="utf-8")


class Asking(CicdCase):
    def test_level_by_level(self) -> None:
        self.assertEqual(kbcicd.ask(self.root)["pipelines"], [{"pipeline": "shop-release", "what": "deploys the shop", "stages": "DEV > IST > PRD > DR"}])
        found = kbcicd.ask(self.root, "Shop-Release")
        self.assertEqual(found["steps"]["DEV"], ["#1 Publish: x", "#2 Make jobs: x", "#3 Run load: x", "#4 Report: z"])  # off in DEV, on in PRD
        self.assertEqual(found["card"], "knowledge-base/cicd/shop-release/pipeline.md")
        here = kbcicd.ask(self.root, "shop-release", stage="dr")
        self.assertEqual(here["steps"], {"DR": ["#1 Publish: x", "#2 Back up: x", "#4 Report: z"]})

    def test_a_stage_counts_its_steps_itself(self) -> None:
        self.facts["stages"][2]["differs"] = [{"n": "2", "step": "Back up", "is": "added"}, {"n": "3", "step": "Run load", "is": "gone"}]
        self.write()
        steps = kbcicd.ask(self.root, "shop-release", step="3", stage="prd")["steps"]
        self.assertEqual([(one["step"], one["n"], one["in_stage"], one["on"]) for one in steps], [("Make jobs", "3", "PRD", True)])
        self.assertEqual([row["n"] + row["line"]["step"] for row in kbcicd.load(self.folder)[0][0].rows("DR")], ["1Publish", "2Back up", "3Make jobs", "4Report"])

    def test_a_number_asked_without_the_stage_names_the_stages_where_it_is_another_step(self) -> None:
        """The agent asked for #8, which only PROD has (switched off), and was told there is no such step."""
        self.facts["stages"][2]["differs"] = [{"n": "2", "step": "Back up", "is": "added"}, {"n": "4", "of": "3", "step": "Run load", "is": "off"}]
        self.write()
        self.assertEqual(kbcicd.ask(self.root, "shop-release", step="3")["same_number_elsewhere"], ["PRD: #3 Make jobs", "DR: #3 Make jobs"])
        self.assertNotIn("same_number_elsewhere", kbcicd.ask(self.root, "shop-release", step="1"))
        with self.assertRaisesRegex(kbstd.KbError, "PRD: #5 Report.*--stage PRD --step 5"):
            kbcicd.ask(self.root, "shop-release", step="5")

    def test_the_pipeline_by_its_number_or_its_name_in_the_ci_system(self) -> None:
        self.facts["name"] = "Shop / Release"
        self.write()
        for query in ("7", "shop / release", "shop-release"):
            self.assertEqual(kbcicd.ask(self.root, query)["pipeline"], "shop-release")
        with self.assertRaisesRegex(kbstd.KbError, "Name the pipeline"):
            kbcicd.ask(self.root, step="3")

    def test_a_step_says_what_it_carries_by_domain(self) -> None:
        one = kbcicd.ask(self.root, "shop-release", step="#1")["steps"][0]
        self.assertEqual(one["carries"], {"files": 3, "objects_by_domain": {"orders": 2, "sales": 1}, "objects": ["sp:Shop.dbo.load_orders", "table:Shop.dbo.customers", "table:Shop.dbo.orders"]})
        self.assertEqual(one["runs_in"], ["DEV", "IST", "PRD", "DR"])
        load = kbcicd.ask(self.root, "shop-release", step="run load")["steps"][0]
        self.assertEqual((load["runs_in"], load["carries"]["not_learned"]), (["DEV", "IST"], {"files": 2, "sample": ["tools/sql/deep/more.sql", "tools/sql/load.sql"]}))

    def test_a_stage_that_runs_the_step_with_other_files(self) -> None:
        self.facts["stages"][2]["differs"] = [{"n": "2", "step": "Back up", "is": "added"}, {"n": "4", "of": "3", "step": "Run load", "is": "changed", "what": "inputs arguments"}]
        self.steps.append({"stage": "PRD", "n": "4", "step": "Run load", "does": "y", "rerun": "unknown", "level": "inferred", "evidence": "e", "deploys": ["tools/sql/load.sql"]})
        self.steps[2]["deploys"] = ["tools/sql/deep/more.sql"]
        self.write()
        self.assertEqual([one["stages"] for one in kbcicd.ask(self.root, "tools/sql/deep/more.sql")["carried_by"]], [["DEV", "IST"]])
        self.assertEqual([one["stages"] for one in kbcicd.ask(self.root, "tools/sql/load.sql")["carried_by"]], [["PRD", "DR"]])

    def test_two_steps_of_one_name_are_told_apart(self) -> None:
        self.steps[1]["step"] = "Run load"
        self.facts["stages"][2]["differs"] = [{"n": "3", "step": "Run load", "is": "off"}]
        self.write()
        pipe = kbcicd.load(self.folder)[0][0]
        self.assertEqual([pipe.runs_in(step) for step in pipe.steps[1:3]], [["DEV", "IST", "PRD", "DR"], ["DEV", "IST"]])

    def test_from_an_object_or_a_file(self) -> None:
        for query in ("table:Shop.dbo.customers", "Shop.dbo.Customers", "customers", "shop_db/Shop/Tables/customers.sql"):
            found = kbcicd.ask(self.root, query)
            self.assertEqual([(one["step"], one["through"]) for one in found["carried_by"]], [("#1 Publish", "_shop/drop/Shop.dacpac")], query)
            self.assertEqual(found["domain"], "sales", query)
        self.assertEqual([one["step"] for one in kbcicd.ask(self.root, "tools/run.py")["run_by"]], ["#3 Run load"])

    def test_nothing_carries_it_is_said_apart_from_not_known(self) -> None:
        found = kbcicd.ask(self.root, "shop_db/docs/a.md")
        self.assertEqual(found["carried_by"], [])
        self.assertIn("No step of a learned pipeline carries it", found["next"])
        self.facts["artifacts"][0].pop("packs")
        self.write()
        found = kbcicd.ask(self.root, "customers")
        self.assertEqual(found["files_not_clear_in"], ["shop-release DEV #1 Publish"])
        self.assertIn("one of them may", found["next"])
        for query, words in (("no_such", "Nothing is called"), ("shop-release", "")):
            if words:
                with self.assertRaisesRegex(kbstd.KbError, words):
                    kbcicd.ask(self.root, query)

    def test_not_known_is_never_none(self) -> None:
        query = "shop_db/docs/a.md"
        for change in (lambda: self.steps[1].update(deploys="unknown"), lambda: (self.steps[1].pop("deploys"), self.steps[1].pop("does"))):
            change()
            self.write()
            self.assertEqual(kbcicd.ask(self.root, query)["files_not_clear_in"], ["shop-release DEV #2 Make jobs"])
        with mock.patch.object(kbcicd.gitread, "listing", side_effect=kbcicd.gitread.GitError("git says no")), self.assertRaisesRegex(kbstd.KbError, "git says no"):
            kbcicd.ask(self.root, query)

    def test_the_read_is_counted(self) -> None:
        for step in ("", "1"):
            event = HookEvent(surface="vscode", event="PostToolUse", session_id="s", cwd=str(self.root), tool_kind="terminal", command="harness kb cicd shop-release", tool_response=json.dumps(kbcicd.ask(self.root, "shop-release", step), indent=2))
            self.assertEqual(kbreads.of_event(self.root, event), ["knowledge-base/cicd/shop-release/steps.jsonl"])

    def test_wrong_names(self) -> None:
        for arguments, words in ((dict(query="other", step="1"), "No learned pipeline"), (dict(query="shop-release", stage="UAT"), "No stage"), (dict(query="shop-release", step="99"), "No step")):
            with self.assertRaisesRegex(kbstd.KbError, words):
                kbcicd.ask(self.root, **arguments)

    def test_patterns(self) -> None:
        for glob, path, hit in (("a/*.sql", "a/b.sql", True), ("a/*.sql", "a/c/b.sql", False), ("a/**/*.sql", "a/b.sql", True), ("a/**/*.sql", "A/c/d/B.SQL", True), ("a/", "a/b/c", True),
                                ("a/**", "ab/c", False), ("**/a/**/b/**/c/**/d", "a/b/c/d", False), ("a/b+c.sql", "a/b+c.sql", True), ("a/?.sql", "a/bb.sql", False)):
            self.assertEqual(bool(kbcicd.pattern(glob).match(path)), hit, (glob, path))


class Form(CicdCase):
    def errors(self) -> str:
        self.write()
        return "\n".join(kbcicd.check_folder(self.root, self.folder)["errors"])

    def test_in_the_form(self) -> None:
        self.assertEqual(kbstd.check(self.root)["problems"], [])
        self.assertEqual(kbstd.check_path(self.root, self.folder)["exit_code"], 0)

    def test_kb_check_reports_it_and_a_knowledge_base_without_it_is_as_before(self) -> None:
        self.steps[0].pop("does")
        self.write()
        found = kbstd.check(self.root)
        self.assertEqual((found["exit_code"], [item["domain"] for item in found["problems"]], found["domains"]), (1, ["cicd"], 2))
        self.assertEqual(kbstd.check(self.root, ["orders"])["errors"], 0)

    def test_a_repository_the_definition_names_and_nobody_registered(self) -> None:
        self.facts["artifacts"].append({"alias": "_far", "repo": "far-scripts"})
        self.line["repos"] = ["far-scripts", "shop_db", "tools"]
        self.steps[0]["runs"] = ["far-scripts/run.py"]
        self.steps[1]["runs"] = ["_far/run.py"]
        self.write()
        found = kbstd.check_path(self.root, self.folder)
        self.assertEqual(found["exit_code"], 0, found)
        self.assertIn("far-scripts", json.dumps(found))
        self.steps[0]["runs"] = ["fra-scripts/run.py"]  # a slip of the hand stays an error
        self.write()
        self.assertEqual(kbstd.check_path(self.root, self.folder)["exit_code"], 1)

    def test_the_copy_of_a_task_needs_only_the_pipeline_it_learns(self) -> None:
        copy = self.root / ".workspace/sandbox/tasks/t/DEV/kb/cicd"
        shutil.copytree(self.folder, copy)
        (self.folder / "other").mkdir()
        (self.folder / "other" / "pipeline.json").write_text("{}", encoding="utf-8")
        index = copy / "index.jsonl"
        index.write_text(index.read_text(encoding="utf-8") + lines([{**self.line, "pipeline": "other"}]), encoding="utf-8")
        self.assertEqual(kbstd.check_path(self.root, copy)["exit_code"], 0)
        index.write_text(index.read_text(encoding="utf-8").replace('"other"', '"nowhere"'), encoding="utf-8")
        self.assertIn("no such folder", " ".join(kbstd.check_path(self.root, copy)["errors"]))

    def test_the_errors(self) -> None:
        def step(**change: object) -> None:
            self.steps[0].update(change)

        cases = ((lambda: step(deploys=["_shop/drop/Shop.dacpac", "nowhere/x.sql"]), "does not start with a registered repository"),
                 (lambda: step(deploys=["sql/load.sql"]), "It may be tools/sql/load.sql"),
                 (lambda: step(deploys=["shop_db/gone/*.sql"]), "matches no file"),
                 (lambda: step(deploys=[], rerun="yes"), "need a `why`"),
                 (lambda: step(rerun="unknown", level="sure"), "`level` is one of"),
                 (lambda: step(level="verified", more="pipeline.md#nothing"), "no heading"),
                 (lambda: step(more=None, check="changed by revision 4"), "to be read again"),
                 (lambda: step(check=None, stage="UAT"), "the stage must be one"),
                 (lambda: step(stage="DEV", n="2"), "there twice|are not those"),
                 (lambda: step(n="1", step="Other"), "not those of its snapshot"),
                 (lambda: (step(step="Publish"), self.line.update(revision=4)), "same revision"),
                 (lambda: (self.line.update(revision=3), self.line.pop("what")), "no `what`"),
                 (lambda: (self.line.update(what="x"), self.shared.clear()), "no line in shared.jsonl"),
                 (lambda: (self.shared.append({"id": "taskgroup:dacpac"}), self.facts["stages"][1].update(steps="same as UAT")), "which is no stage"),
                 (lambda: (self.facts["stages"][1].update(steps="same as DEV"), self.facts["artifacts"][0].update(packs=[{"file": "drop/Shop.dacpac", "from": ["shop_db/None/**"]}])), "matches no file"))
        for change, words in cases:
            change()
            self.assertRegex(self.errors(), words)

    def test_a_line_that_is_no_json_and_a_folder_with_no_line(self) -> None:
        with (self.pipe / "steps.jsonl").open("a", encoding="utf-8") as file:
            file.write("{oops\n[1]\n")
        (self.folder / "other").mkdir()
        found = "\n".join(kbcicd.check_folder(self.root, self.folder)["errors"])
        self.assertIn("steps.jsonl line 6", found)
        self.assertIn("steps.jsonl line 7", found)
        self.assertIn("other: it has no line", found)

    def test_odd_values_do_not_raise(self) -> None:
        for facts in ({"stages": None, "artifacts": None}, {"stages": ["x"], "artifacts": ["y"], "uses": 3}, {"stages": [{"name": "DEV", "steps": "same as DEV"}, {"name": "B", "steps": "same as C"}, {"name": "C", "steps": "same as B"}]}):
            self.facts = facts
            self.write()
            kbcicd.check_folder(self.root, self.folder)
            kbcicd.ask(self.root, "shop-release")
            kbcicd.ask(self.root, "customers")

    def test_what_is_not_written_yet(self) -> None:
        for change, words in ((lambda: self.steps[0].pop("evidence"), "`evidence` is not filled in"),
                              (lambda: self.steps[0].update(evidence="e", picks="some"), "`picks` is one of"),
                              (lambda: self.steps[0].update(picks="changed", deploys=["shop_db/**/a/**/b/**/c/**"]), "At most three"),
                              (lambda: (self.steps[0].pop("deploys"), self.shared[0].update(what="")), "has no `what`"),
                              (lambda: (self.shared[0].update(what="x"), setattr(self, "card", CARD.replace("Deploys the shop.", "<What it deploys.>"))), "not written yet"),
                              (lambda: setattr(self, "card", CARD + "\n## Not known\n"), "not written yet: Not known")):
            change()
            self.assertRegex(self.errors(), words)

    def test_a_stage_that_differs_is_checked_too(self) -> None:
        back_up = self.steps.pop()
        self.assertRegex(self.errors(), "PRD adds step #2")
        self.steps += [back_up, {**back_up, "stage": "IST"}]
        self.assertRegex(self.errors(), "step IST #2 Back up: pipeline.json does not name")

    def test_the_index_says_what_the_facts_say(self) -> None:
        self.line.update(stages=["DEV"], definition=8, repos=["x"])
        found = self.errors()
        for field in ("stages", "definition", "repos"):
            self.assertIn(f"says `{field}`", found)

    def test_an_artifact_to_look_at_again(self) -> None:
        self.facts["artifacts"][0]["check"] = "it was from a"
        self.assertIn("artifact _shop is to be looked at again", self.errors())

    def test_one_pipeline_is_not_the_folder(self) -> None:
        with self.assertRaisesRegex(kbstd.KbError, "whole folder"):
            kbstd.check_path(self.root, self.pipe)

    def test_several_jobs_need_their_names(self) -> None:
        self.shot["stages"]["DEV"]["steps"][3]["job"] = "K"
        self.assertIn("steps of stage DEV", self.errors())

    def test_files_with_a_mark_in_front(self) -> None:
        for path in self.folder.rglob("*.json*"):
            path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())
        self.assertEqual(kbcicd.check_folder(self.root, self.folder)["errors"], [])

    def test_a_folder_that_is_not_there(self) -> None:
        for name in ("cicd", "orders"):
            with self.assertRaisesRegex(kbstd.KbError, "no folder"):
                kbstd.check_path(self.root, self.root / "gone" / name)

    def test_a_path_of_one_computer(self) -> None:
        self.card += "\nsee /Users/ana/x\n"
        self.assertIn("path of one computer", self.errors())


if __name__ == "__main__":
    unittest.main()
