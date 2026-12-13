"""`cicd/` in the knowledge base (smars-beta): `harness kb cicd` and the form that `kb check` checks."""

from __future__ import annotations

import json
import os
import unittest
from unittest import mock

from support import HarnessTestCase, make_repo

from core import kbcicd, kbstd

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
        self.line = {"pipeline": "shop-release", "what": "deploys the shop", "kind": "classic release", "definition": 7, "revision": 3, "repos": ["shop_db"], "stages": ["DEV", "IST", "PRD", "DR"], "card": "shop-release/pipeline.md"}
        self.facts = {"definition": 7, "revision": 3, "artifacts": [{"alias": "_shop", "built_by": "shop-ci", "packs": [{"file": "drop/Shop.dacpac", "from": ["shop_db/Shop/**"]}]}, {"alias": "_tools", "repo": "tools"}],
                      "stages": [{"name": "DEV", "starts": "now", "steps": "own"}, {"name": "IST", "starts": "after DEV", "steps": "same as DEV"},
                                 {"name": "PRD", "starts": "after IST", "steps": "as DEV", "differs": [{"n": "2", "step": "Back up", "is": "added"}, {"n": "4", "of": "3", "step": "Run load", "is": "off"}, {"n": "2", "step": "Make jobs", "is": "gone"}, {"n": "5", "of": "4", "step": "Report", "is": "on"}]},
                                 {"name": "DR", "starts": "after PRD", "steps": "same as PRD"}], "uses": ["taskgroup:dacpac"], "variables": [], "secrets": ["Key"]}
        filled = {"does": "x", "rerun": "unknown", "level": "inferred"}
        self.steps = [{"stage": "DEV", "n": "1", "step": "Publish", **filled, "deploys": ["_shop/drop/Shop.dacpac"], "group": "taskgroup:dacpac"},
                      {"stage": "DEV", "n": "2", "step": "Make jobs", **filled, "deploys": ["shop_db/jobs/*.sql"]},
                      {"stage": "DEV", "n": "3", "step": "Run load", **filled, "rerun": "no", "why": "batches", "runs": ["_tools/run.py"], "deploys": ["tools/sql/"], "more": "pipeline.md#traps"},
                      {"stage": "DEV", "n": "4", "step": "Report", "off": True},
                      {"stage": "PRD", "n": "2", "step": "Back up", **filled}]
        self.shared = [{"id": "taskgroup:dacpac", "what": "publishes", "used_by": ["shop-release"]}]
        self.shot = {"definition": 7, "revision": 3, "stages": {"DEV": {"steps": [{"n": step["n"], "job": "J", "name": step["step"], "on": True, "mark": "a"} for step in self.steps[:4]]}, "IST": {}, "PRD": {}, "DR": {}}}
        self.card = CARD
        self.write()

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
        self.assertEqual(found["steps"]["DEV"], ["#1 Publish: x", "#2 Make jobs: x", "#3 Run load: x", "#4 Report: ?"])  # off in DEV, on in PRD
        self.assertEqual(found["card"], "knowledge-base/cicd/shop-release/pipeline.md")
        here = kbcicd.ask(self.root, "shop-release", stage="dr")
        self.assertEqual(here["steps"], {"DEV": ["#1 Publish: x", "#4 Report: ?"], "PRD": ["#2 Back up: x"]})

    def test_a_step_says_what_it_carries_by_domain(self) -> None:
        one = kbcicd.ask(self.root, "shop-release", step="#1")["steps"][0]
        self.assertEqual(one["carries"], {"files": 3, "objects_by_domain": {"orders": 2, "sales": 1}, "objects": ["sp:Shop.dbo.load_orders", "table:Shop.dbo.customers", "table:Shop.dbo.orders"]})
        self.assertEqual(one["runs_in"], ["DEV", "IST", "PRD", "DR"])
        load = kbcicd.ask(self.root, "shop-release", step="run load")["steps"][0]
        self.assertEqual((load["runs_in"], load["carries"]["not_learned"]), (["DEV", "IST"], {"files": 2, "sample": ["tools/sql/deep/more.sql", "tools/sql/load.sql"]}))

    def test_a_stage_that_runs_the_step_with_other_files(self) -> None:
        self.facts["stages"][2]["differs"] = [{"n": "2", "step": "Back up", "is": "added"}, {"n": "4", "of": "3", "step": "Run load", "is": "changed", "what": "inputs arguments"}]
        self.steps.append({"stage": "PRD", "n": "4", "step": "Run load", "does": "y", "rerun": "unknown", "level": "inferred", "deploys": ["tools/sql/load.sql"]})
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

    def test_wrong_names(self) -> None:
        for arguments, words in ((dict(query="other", step="1"), "No learned pipeline"), (dict(query="shop-release", stage="UAT"), "No stage"), (dict(query="shop-release", step="99"), "No step")):
            with self.assertRaisesRegex(kbstd.KbError, words):
                kbcicd.ask(self.root, **arguments)

    def test_patterns(self) -> None:
        for glob, path, hit in (("a/*.sql", "a/b.sql", True), ("a/*.sql", "a/c/b.sql", False), ("a/**/*.sql", "a/b.sql", True), ("a/**/*.sql", "A/c/d/B.SQL", True), ("a/", "a/b/c", True),
                                ("a/**", "ab/c", False), ("a/b+c.sql", "a/b+c.sql", True), ("a/?.sql", "a/bb.sql", False)):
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

    def test_a_folder_that_is_not_there(self) -> None:
        for name in ("cicd", "orders"):
            with self.assertRaisesRegex(kbstd.KbError, "no folder"):
                kbstd.check_path(self.root, self.root / "gone" / name)

    def test_a_path_of_one_computer(self) -> None:
        self.card += "\nsee /Users/ana/x\n"
        self.assertIn("path of one computer", self.errors())


if __name__ == "__main__":
    unittest.main()
