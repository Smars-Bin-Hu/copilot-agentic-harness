"""The server each stage of a pipeline deploys to (smars-beta): what the questions say of it, what `kb check` says, and how `ado release-skeleton` finds it."""

from __future__ import annotations

import json
import unittest

import test_ado_defview as view
import test_ado_skeleton as skeleton
from kbsample import SAMPLE_SYSTEMS, sample_kb
from support import GIT, HarnessTestCase
from test_kbdomain import english

from core import kbcicd, kbdomain, kbstages, kbsystems

NEW = {"env": "ist", "name": "ORDSIST02", "aliases": ["ords-ist.corp.example"], "level": "supported", "evidence": "said by the person who runs it",
       "services": [{"kind": "sqlserver", "port": 1450, "what": "the orders databases"}]}


@unittest.skipUnless(GIT, "git is not installed")
class MovedCase(HarnessTestCase):
    """IST moved to a new server: the stage `IST` deploys to the old one, `IST Next` to the new one."""

    def setUp(self) -> None:
        english(self)
        super().setUp()
        self.kb = sample_kb(self.root)
        self.system = self.kb / "systems" / "ords" / "system.json"
        self.pipe = self.kb / "cicd" / "shop-release" / "pipeline.json"
        self.change(self.system, lambda facts: (facts["servers"][1].update(status="retiring"), facts["servers"].insert(2, dict(NEW))))
        self.change(self.pipe, lambda facts: facts["stages"].insert(2, {"name": "IST Next", "starts": "after IST", "servers": ["ORDSIST02"], "servers_from": "variable SqlServer", "steps": "same as DEV"}))

    @staticmethod
    def change(path, how) -> None:
        facts = json.loads(path.read_text(encoding="utf-8"))
        how(facts)
        path.write_text(json.dumps(facts), encoding="utf-8")

    def stage(self, at: int, **fields) -> None:
        self.change(self.pipe, lambda facts: facts["stages"][at].update(fields))

    def forget(self, *at: int) -> None:
        self.change(self.pipe, lambda facts: [facts["stages"][one].pop(key, None) for one in at for key in ("servers", "servers_from")])


class AskingTests(MovedCase):
    CHAIN = "DEV: ORDSDEV01 > IST: ORDSIST01 [old, being replaced] > IST Next: ORDSIST02 [in use] > PRD: ORDSPRD01"

    def test_the_sheet_of_the_domain_has_the_servers(self) -> None:
        lines = kbdomain.sheet(self.root, "Orders")["lines"]
        self.assertIn(f"cicd: shop-release ({self.CHAIN}), objects deployed", next(line for line in lines if line.startswith("cicd")))
        self.assertIn("ist ORDSIST02 [in use]: no connection \u00b7 ist ORDSIST01 [old, being replaced]: ords-ist", next(line for line in lines if line.startswith("system: ORDS")))

    def test_a_pipeline_and_an_object(self) -> None:
        found = kbcicd.ask(self.root, "shop-release")
        self.assertEqual([(one["stage"], one["servers"]) for one in found["stages"]][1:3], [("IST", ["ORDSIST01 (ist ORDS), old, being replaced"]), ("IST Next", ["ORDSIST02 (ist ORDS), in use"])])
        self.assertNotIn("servers_not_known", found)
        found = kbcicd.ask(self.root, "sp:Shop.dbo.load_orders")
        self.assertEqual(found["servers"], {"shop-release": self.CHAIN})
        self.assertNotIn("servers_not_known", found)

    def test_a_system_names_the_stages_that_reach_each_server(self) -> None:
        found = kbsystems.ask(self.root, "ORDS", env="ist")
        self.assertEqual([line for line in found["servers"] if not line.startswith("- ")],
                         ["ist ORDSIST02 (also called ords-ist.corp.example), in use, level supported, deployed to by shop-release IST Next",
                          "ist ORDSIST01, old, being replaced, Windows Server 2019 Standard, level verified, deployed to by shop-release IST"])
        self.assertTrue(found["which_server"][0].startswith("ist means ORDSIST02, the server in use (deployed to by shop-release IST Next)"), found["which_server"])
        self.assertNotIn("which_server", kbsystems.ask(self.root, "ORDS", env="dev"))
        self.assertNotIn("stages_not_known", found)
        self.assertIn("deployed to by shop-release IST Next", kbsystems.ask(self.root, "ords-ist.corp.example,1450")["servers"][0])

    def test_what_nobody_wrote_is_said_and_not_guessed(self) -> None:
        self.forget(1, 2)
        self.stage(3, servers=[])
        self.assertIn("(DEV: ORDSDEV01 > IST: server not known > IST Next: server not known > PRD: no server)", kbdomain.sheet(self.root, "Orders")["lines"][3])
        found = kbcicd.ask(self.root, "shop-release")
        self.assertEqual([one["servers"] for one in found["stages"]][1:], ["server not known", "server not known", []])
        self.assertIn("deploy to: IST, IST Next. ", found["servers_not_known"])
        self.assertIn("deploy to: shop-release: IST, IST Next. ", kbcicd.ask(self.root, "sp:Shop.dbo.load_orders")["servers_not_known"])
        self.assertIn("(which stage deploys to it is not recorded)", kbsystems.ask(self.root, "ORDS", env="ist")["which_server"][0])
        self.assertIn("shop-release: IST, IST Next", kbsystems.ask(self.root, "ORDS", env="ist")["stages_not_known"][0])
        self.assertNotIn("stages_not_known", kbsystems.ask(self.root, "ORDS", env="dev"))  # its server has its stage: nothing to warn of

    def test_no_stage_has_a_server_yet(self) -> None:
        self.forget(0, 1, 2, 3)
        self.assertIn("shop-release (DEV > IST > IST Next > PRD; which server each deploys to: not known)", kbdomain.sheet(self.root, "Orders")["lines"][3])

    def test_a_system_in_a_task_is_asked_with_the_pipeline_beside_it(self) -> None:
        self.forget(2)
        beside = self.root / "task" / "DEV" / "kb"
        for part in ("systems/ords/system.json", "systems/ords/system.md", "cicd/shop-release/pipeline.json"):
            (beside / part).parent.mkdir(parents=True, exist_ok=True)
            (beside / part).write_text((self.kb / part).read_text(encoding="utf-8"), encoding="utf-8")
        self.change(beside / "cicd/shop-release/pipeline.json", lambda facts: facts["stages"][2].update(servers=["ORDSIST02"], servers_from="said"))
        self.assertIn("IST Next", kbsystems.ask(self.root, "ORDS", env="ist", folder=beside / "systems")["servers"][0])


class RepositoryTests(MovedCase):
    def test_the_repositories_of_a_system_come_from_its_domains(self) -> None:
        self.assertEqual(kbsystems.ask(self.root, "ORDS")["repos"], ["shop_db (or of WHSE: the domains do not tell)"])
        sales = self.kb / "domains" / "Sales" / "domain.yaml"
        sales.write_text(sales.read_text(encoding="utf-8") + "systems:\n  - name: ORDS\n    role: processing\n    level: verified\n", encoding="utf-8")
        self.assertEqual((kbsystems.ask(self.root, "ORDS")["repos"], kbsystems.ask(self.root, "WHSE")["repos"]), (["shop_db"], []))  # a domain of one system settles it
        self.assertTrue(kbsystems.ask(self.root, "Shop_DB")["systems"][0].startswith("ORDS "))
        self.assertEqual(len(kbsystems.ask(self.root, "shop_db")["systems"]), 1)


class CheckingTests(MovedCase):
    def said(self, kind: str = "errors") -> str:
        return "\n".join(kbcicd.check_folder(self.root, self.kb / "cicd")[kind])

    def test_each_wrong_form_has_its_words(self) -> None:
        for fields, words in (({"servers": "ORDSIST02"}, "`servers` is a list"), ({"servers": ["NOPE01"]}, "no system under systems/ has the server `NOPE01`"),
                              ({"servers": ["ords-ist.corp.example"]}, "another name of the server `ORDSIST02`"), ({"servers": ["ORDSIST02"], "servers_from": ""}, "needs `servers_from`"),
                              ({"servers": ["ORDSIST02"], "servers_from": "x", "servers_check": "why"}, "looked at again: why")):
            self.stage(2, **fields)
            self.assertIn("stage IST Next", self.said())
            self.assertIn(words, self.said())

    def test_a_stage_without_a_server_is_a_warning(self) -> None:
        self.assertNotIn("servers", self.said() + self.said("warnings"))
        self.forget(1)
        self.assertNotIn("servers", self.said())
        self.assertIn("no `servers` for these stages: IST.", self.said("warnings"))
        for folder in (self.kb / "systems").iterdir():  # nobody learned a system: there is nothing a stage could name
            folder.rename(self.root / folder.name)
        self.assertNotIn("no `servers`", self.said("warnings"))

    def test_the_status_of_a_server(self) -> None:
        self.change(self.system, lambda facts: facts["servers"][1].update(status="old"))
        self.assertIn("one of: coming, retiring", "\n".join(kbsystems.check_folder(self.root, self.kb / "systems")["errors"]))


class NamedInTests(MovedCase):
    def test_a_server_by_any_of_its_names(self) -> None:
        places = kbstages.Places(self.root)
        for text, wanted in (("ORDSIST02", ["ORDSIST02"]), ("tcp:ordsist02,1450", ["ORDSIST02"]), ("Data Source=ords-ist.corp.example,1450;Initial Catalog=orders", ["ORDSIST02"]),
                             ("ords-ist", ["ORDSIST02"]), ("ORDSIST02.other.example.com", ["ORDSIST02"]), ("\\\\ordsist01\\Feeds\\in", ["ORDSIST01"]), ("ordsdev01.example.local", ["ORDSDEV01"]),
                             ("ordsist01;ordsist02", ["ORDSIST01", "ORDSIST02"]), ("$(SqlServer)", []), ("ORDSIST021", []), ("ordsist01.dacpac", []), ("orders", []), ("", [])):
            self.assertEqual(places.named_in(text), wanted, text)


class SkeletonTests(skeleton.Skeleton):
    """`ado release-skeleton` with a registered system beside the pipeline in the task's DEV/."""

    def setUp(self) -> None:
        super().setUp()
        self.addCleanup(view.GROUPS.clear)
        facts = json.loads(json.dumps(SAMPLE_SYSTEMS["ords"]))
        facts["servers"].insert(2, dict(NEW))
        place = self.root / skeleton.OUT / ".." / "systems" / "ords"
        place.mkdir(parents=True)
        (place / "system.json").write_text(json.dumps(facts), encoding="utf-8")

    def variables(self, at: int, **values: str) -> None:
        view.DEFINITION["environments"][at]["variables"] = {key: {"value": value} for key, value in values.items()}

    def stages(self) -> dict:
        return {one["name"]: one for one in json.loads((self.folder / "pipeline.json").read_text(encoding="utf-8"))["stages"]}

    def write_stage(self, name: str, **fields) -> None:
        facts = json.loads((self.folder / "pipeline.json").read_text(encoding="utf-8"))
        next(one for one in facts["stages"] if one["name"] == name).update(fields)
        (self.folder / "pipeline.json").write_text(json.dumps(facts), encoding="utf-8")

    def test_the_server_a_stage_names(self) -> None:
        self.variables(0, SqlServer="Data Source=ordsdev01,1450;Password=hunter2")
        self.variables(1, SqlServer="ORDSIST01", Archive="ORDSPRD01")
        view.DEFINITION["environments"][2]["variableGroups"] = [31]
        view.GROUPS.append({"id": 31, "name": "orders-qat", "variables": {"Host": {"value": "ordsqat01"}, "Key": {"value": "ORDSDEV01", "isSecret": True}}})
        view.DEFINITION["environments"][3]["deployPhases"][0]["workflowTasks"][0]["inputs"]["target"] = "ORDSPRD01"
        out = self.run_it()
        stages = self.stages()
        self.assertEqual([(stages[name].get("servers"), stages[name].get("servers_from")) for name in ("DEV", "IST", "QAT", "PRD", "Notify")],
                         [(["ORDSDEV01"], "variable SqlServer"), (None, None), (["ORDSQAT01"], "variable Host of the group orders-qat"), (["ORDSPRD01"], "input target of step #1 Extract files"), (None, None)])
        self.assertIn("IST: its settings name ORDSIST01 (variable SqlServer); ORDSPRD01 (variable Archive)", out)
        self.assertIn("server not known: ", out)
        everything = out + "".join(path.read_text(encoding="utf-8") for path in (self.root / skeleton.OUT).rglob("*") if path.is_file())
        self.assertNotIn("hunter2", everything)
        self.assertNotIn("sql-dev-01", everything)

    def test_what_every_stage_shares_says_nothing_of_one(self) -> None:
        view.DEFINITION["variables"]["LogServer"] = {"value": "ORDSPRD01"}
        out = self.run_it()
        self.assertFalse([one for one in self.stages().values() if "servers" in one])
        self.assertIn("DEV: its settings name ORDSPRD01 (variable LogServer)", out)

    def test_again_what_was_written_stays_and_a_move_is_marked(self) -> None:
        self.variables(0, SqlServer="ordsdev01")
        self.variables(1, SqlServer="ordsist01")
        self.run_it()
        self.write_stage("QAT", servers=["ORDSQAT01"], servers_from="said by the person who runs it")
        self.write_stage("Notify", servers=[])
        self.run_it()
        self.assertEqual((self.stages()["QAT"]["servers"], self.stages()["Notify"]["servers"]), (["ORDSQAT01"], []))
        self.assertFalse([one for one in self.stages().values() if "servers_check" in one])
        self.variables(1, SqlServer="ordsist02")  # the stage deploys to the new server now
        out = self.run_it()
        self.assertEqual((self.stages()["IST"]["servers"], self.stages()["IST"]["servers_check"]), (["ORDSIST01"], "revision 14 names ORDSIST02 (variable SqlServer)"))
        self.assertIn("TO CHECK", out)
        self.run_it()
        self.assertIn("servers_check", self.stages()["IST"])  # until somebody takes it out

    def test_stages_that_swapped_their_names(self) -> None:
        self.run_it()
        self.write_stage("IST", servers=["ORDSIST01"], servers_from="said")
        self.write_stage("QAT", servers=["ORDSQAT01"], servers_from="said")
        view.DEFINITION["environments"][1]["name"], view.DEFINITION["environments"][2]["name"] = "QAT", "IST"
        self.run_it()
        self.assertEqual((self.stages()["IST"]["servers"], self.stages()["QAT"]["servers"]), (["ORDSQAT01"], ["ORDSIST01"]))

    def test_no_system_is_registered(self) -> None:
        (self.root / skeleton.OUT / ".." / "systems").rename(self.root / "away")
        self.assertIn("learn the system first", self.run_it())


for _name in dir(skeleton.Skeleton):  # the tests it inherits run in their own files
    if _name.startswith("test_") and _name not in vars(SkeletonTests):
        setattr(SkeletonTests, _name, None)
