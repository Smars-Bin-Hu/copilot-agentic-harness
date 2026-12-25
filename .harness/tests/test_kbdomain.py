"""`harness kb domain <name>`: the sheet of one domain, and the same sheet in the answers of `task set-domain` and `task new --domain`."""

from __future__ import annotations

import json
import os
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from kbsample import sample_kb
from support import GIT, HarnessTestCase, run_git
from taskcase import SessionCase

from core import connections, gitread, kbdomain, kbstd, messages

SHOP = "shop-release (DEV: ORDSDEV01 > IST: ORDSIST01 > PRD: ORDSPRD01)"
BARE = "which server each deploys to: not known"
ORDS = ("system: ORDS (processing) Orders platform. dev ORDSDEV01: ords-dev, ords-dev-stage, ords-dev-files \u00b7 ist ORDSIST01: ords-ist \u00b7 "
        "qat ORDSQAT01: no connection \u00b7 prod ORDSPRD01: no connection; harness kb system ORDS")
WHSE = "system: WHSE (target) Warehouse. dev WHSEDEV01: whse-dev \u00b7 prod WHSEPRD01: no connection; harness kb system WHSE"


def english(case: unittest.TestCase) -> None:
    patched = mock.patch.dict(os.environ, {"HARNESS_LANGUAGE": "en"})
    patched.start()
    case.addCleanup(patched.stop)
    messages.reset()
    case.addCleanup(messages.reset)


def index(rows: list) -> str:
    return "".join(json.dumps({"id": ident, "type": kind, "repo": "shop_db", "sources": [{"path": path, "sha": ""}], "card": f"objects/{kind}.md#{ident}", "level": "verified"}) + "\n"
                   for ident, kind, path in rows)


NO_SYSTEM = "system: none named in domain.yaml: where it runs is not in the knowledge base yet"


@unittest.skipUnless(GIT, "git is not installed")
class SheetTests(HarnessTestCase):
    def setUp(self) -> None:
        english(self)
        super().setUp()
        self.kb = sample_kb(self.root)
        self.orders = self.kb / "domains" / "Orders"
        self.commit = run_git(self.root / "repos" / "shop_db", "rev-parse", "HEAD")[:7]

    def lines(self, name: str = "Orders") -> list:
        return kbdomain.sheet(self.root, name)["lines"]

    def line_of(self, label: str) -> str:
        found = [line for line in self.lines() if line.startswith(f"{label}: ")]
        self.assertEqual(len(found), 1, found)
        return found[0]

    def system_lines(self) -> list:
        return [line for line in self.lines() if line.startswith("system: ")]

    def name_systems(self, *names: str) -> None:
        self.spec(systems="systems:\n" + "".join(f"  - {json.dumps(name)}\n" for name in names))

    def facts(self, code: str, servers: list, name: str = "A system") -> None:
        folder = self.kb / "systems" / code.lower()
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "system.json").write_text(json.dumps({"schema_version": 1, "code": code, "name": name, "what": "w", "servers": servers}), encoding="utf-8")

    def expected(self) -> list:
        return ["read first: knowledge-base/domains/Orders/architecture.md; objects: 3 (1 job, 1 sp, 1 table); one card: harness kb show <id>",
                'starts at: job:Orders Nightly; harness kb show "job:Orders Nightly"',
                f"code: shop_db@main {self.commit}; harness kb stale --domain Orders",
                f"cicd: {SHOP}, objects deployed: 3 of 3; harness kb cicd shop-release",
                ORDS, WHSE]

    def spec(self, description: str = "d", entry_points: str = "[]", systems: str = "") -> None:
        (self.orders / "domain.yaml").write_text(f"schema_version: 1\ndomain: Orders\ndescription: {description}\nsources: []\nentry_points: {entry_points}\n{systems}", encoding="utf-8")

    def test_the_whole_sheet(self) -> None:
        found = kbdomain.sheet(self.root, "Orders")
        self.assertEqual(sorted(found), ["domain", "lines", "next", "what"])
        self.assertEqual(found["domain"], "Orders")
        self.assertEqual(found["what"], "Loads the orders of the shop every night and hands the ready ones to the warehouse.")
        self.assertEqual(found["lines"], self.expected())

    def test_a_domain_without_entry_points(self) -> None:
        self.assertEqual(self.lines("Sales"), ["read first: knowledge-base/domains/Sales/architecture.md; objects: 1 (1 table); one card: harness kb show <id>",
                                               f"code: shop_db@main {self.commit}; harness kb stale --domain Sales",
                                               f"cicd: {SHOP}, objects deployed: 1 of 1; harness kb cicd shop-release", NO_SYSTEM])

    def test_the_name_in_any_case(self) -> None:
        found = kbdomain.sheet(self.root, "orders")
        self.assertEqual(found["domain"], "Orders")
        self.assertEqual(found["lines"], self.expected())

    def test_no_such_domain_names_the_known_ones(self) -> None:
        with self.assertRaises(kbstd.KbError) as caught:
            kbdomain.sheet(self.root, "nope")
        self.assertIn("Orders, Sales", str(caught.exception))

    def test_no_cicd_folder(self) -> None:
        (self.kb / "cicd").rename(self.kb / "gone")
        self.assertEqual(self.lines(), [*self.expected()[:3], ORDS, WHSE])

    def test_objects_that_no_pipeline_deploys(self) -> None:
        (self.orders / "objects" / "index.jsonl").write_text(index([("table:Shop.dbo.orders", "table", "docs/a.md")]), encoding="utf-8")
        self.assertFalse([line for line in self.lines() if line.startswith("cicd")])

    def test_a_step_that_is_off_deploys_nothing(self) -> None:
        steps = self.kb / "cicd" / "shop-release" / "steps.jsonl"
        steps.write_text("".join(json.dumps({**json.loads(line), "off": True}) + "\n" for line in steps.read_text(encoding="utf-8").splitlines()), encoding="utf-8")
        self.assertEqual(self.lines(), [*self.expected()[:3], ORDS, WHSE])

    def test_no_entry_points(self) -> None:
        self.spec()
        self.assertFalse([line for line in self.lines() if line.startswith(("starts at", "code"))])

    def test_an_empty_index(self) -> None:
        (self.orders / "objects" / "index.jsonl").write_text("", encoding="utf-8")
        self.assertEqual(self.lines(), ["read first: knowledge-base/domains/Orders/architecture.md", *self.expected()[1:3], ORDS, WHSE])

    def test_a_domain_with_nothing_learned(self) -> None:
        (self.kb / "domains" / "finance").mkdir()
        found = kbdomain.sheet(self.root, "finance")
        self.assertEqual((found["what"], found["lines"], found["next"]), ("", [], messages.text("kbdomain.next.empty")))

    def test_a_domain_yaml_that_cannot_be_read(self) -> None:
        for text in ("\tdomain: x\n", "- a list\n"):
            (self.orders / "domain.yaml").write_text(text, encoding="utf-8")
            with self.assertRaises(kbstd.KbError) as caught:
                kbdomain.sheet(self.root, "Orders")
            self.assertIn("domain.yaml cannot be read", str(caught.exception))

    def test_long_words_are_cut(self) -> None:
        long = "x" * 3000
        self.spec("word " * 2000, json.dumps([f"job:{long}{n}" for n in range(8)]))
        (self.orders / "objects" / "index.jsonl").write_text(index([(f"table:{long}{n}", str(n) + long, "Shop/Tables/orders.sql") for n in range(8)]), encoding="utf-8")
        found = kbdomain.sheet(self.root, "Orders")
        self.assertEqual(len(found["what"]), 200)
        self.assertTrue(found["what"].endswith("..."))
        self.assertIn("+5 more", found["lines"][0])
        self.assertTrue(found["lines"][1].endswith("+5 more; harness kb show <id>"))
        self.assertTrue(all(len(line) < 450 for line in found["lines"]), [len(line) for line in found["lines"]])

    def pipeline(self, name: str, stages: list, steps: int = 1, glob: str = "shop_db/Shop/**") -> None:
        folder = self.kb / "cicd" / name
        folder.mkdir(parents=True)
        (folder / "pipeline.json").write_text(json.dumps({"stages": [{"name": stage, "steps": "own" if not at else f"same as {stages[0]}"} for at, stage in enumerate(stages)]}), encoding="utf-8")
        (folder / "steps.jsonl").write_text("".join(json.dumps({"stage": stages[0], "n": str(n), "step": f"s{n}", "deploys": [glob]}) + "\n" for n in range(1, steps + 1)), encoding="utf-8")

    def test_many_pipelines_and_stages(self) -> None:
        for n in range(4):
            self.pipeline(f"extra-{n}", ["DEV", "IST", "QAT", "PRD"], glob="shop_db/Shop/Tables/orders.sql")
        line = self.line_of("cicd")
        self.assertEqual(line, f"cicd: {SHOP}, objects deployed: 3 of 3; extra-0 (DEV > IST > QAT > PRD; {BARE}), objects deployed: 1 of 3; "
                               f"extra-1 (DEV > IST > QAT > PRD; {BARE}), objects deployed: 1 of 3; +2 more; harness kb cicd <pipeline>")

    def test_the_four_environments_are_all_named(self) -> None:
        for names, shown in ((["DEV"], "DEV"), (["DEV", "IST", "QAT", "PRD"], "DEV > IST > QAT > PRD"), (["DEV", "IST", "IST Next", "QAT", "PRD"], "DEV > IST > IST Next > QAT > PRD"),
                             ([f"s{n}" for n in range(30)], "s0 > s1 > s2 > s3 > s4 > s5 > +23 more > s29")):
            self.assertEqual(kbdomain.staged(names), shown)

    def test_a_pipeline_of_an_unexpected_form_is_named(self) -> None:
        folder = self.kb / "cicd" / "odd"
        folder.mkdir()
        (folder / "pipeline.json").write_text(json.dumps({"stages": [{"name": "DEV"}, {"name": "IST", "steps": "as DEV", "differs": [{"is": "added", "n": "\u00b2"}]}]}), encoding="utf-8")
        (folder / "steps.jsonl").write_text(json.dumps({"stage": "DEV", "n": "1", "step": "s"}) + "\n", encoding="utf-8")
        line = self.line_of("cicd")
        self.assertIn("objects deployed: 3 of 3", line)
        self.assertIn("odd cannot be read (harness kb check)", line)

    def test_a_pipeline_whose_files_cannot_be_read_is_named(self) -> None:
        folder = self.kb / "cicd" / "shop-release"
        steps, facts = (folder / "steps.jsonl").read_text(encoding="utf-8"), (folder / "pipeline.json").read_text(encoding="utf-8")
        for name, text in (("steps.jsonl", "garbage\n"), ("pipeline.json", "{bad"), ("pipeline.json", "[]")):
            (folder / name).write_text(text, encoding="utf-8")
            self.assertEqual(self.line_of("cicd"), "cicd: shop-release cannot be read (harness kb check); harness kb cicd <pipeline>", name)
            (folder / "steps.jsonl").write_text(steps, encoding="utf-8")
            (folder / "pipeline.json").write_text(facts, encoding="utf-8")
        self.assertIn("objects deployed: 3 of 3", self.line_of("cicd"))

    def test_the_entry_points_end_in_their_command(self) -> None:
        self.spec(entry_points='["sp:Shop.dbo.load_orders"]')
        self.assertEqual(self.line_of("starts at"), "starts at: sp:Shop.dbo.load_orders; harness kb show sp:Shop.dbo.load_orders")
        self.spec(entry_points='["job:Orders Nightly", "sp:Shop.dbo.load_orders"]')
        self.assertEqual(self.line_of("starts at"), "starts at: job:Orders Nightly, sp:Shop.dbo.load_orders; harness kb show <id>")
        self.spec(entry_points=json.dumps(["job:" + "n" * 200]))  # a cut id finds nothing: the command does not carry it
        self.assertTrue(self.line_of("starts at").endswith("; harness kb show <id>"))
        self.spec(entry_points=json.dumps(['job:say "hi"']))
        self.assertTrue(self.line_of("starts at").endswith("; harness kb show <id>"))

    def test_a_big_domain_gives_a_sheet_of_the_same_size(self) -> None:
        rows = [(f"sp:Shop.dbo.p{n}", f"type{n % 7}", f"Shop/Procs/p{n}.sql") for n in range(5000)]
        (self.orders / "objects" / "index.jsonl").write_text(index(rows), encoding="utf-8")
        self.spec("d " * 500, json.dumps([f"job:j{n}" for n in range(200)]))
        for n in range(10):
            self.pipeline(f"big-{n}", ["DEV", "IST", "PRD"], steps=60, glob=f"shop_db/Shop/**/p{n}*.sql")
        found = kbdomain.sheet(self.root, "Orders")
        self.assertEqual(len(found["lines"]), 4)  # read first, starts at, cicd, system (no sources)
        self.assertLessEqual(len(found["lines"]), kbdomain.LINES)
        self.assertTrue(all(len(line) < 450 for line in found["lines"]), found["lines"])
        self.assertIn("objects: 5000 (", found["lines"][0])
        self.assertIn("+4 more", found["lines"][0])
        self.assertIn("+197 more", found["lines"][1])
        self.assertIn(f"big-1 (DEV > IST > PRD; {BARE}), objects deployed: 1111 of 5000", found["lines"][2])
        self.assertIn("+8 more; harness kb cicd <pipeline>", found["lines"][2])

    def test_a_name_that_is_not_registered(self) -> None:
        self.name_systems("NOPE", "whse")
        self.assertEqual(self.system_lines(), ["system: NOPE: not registered under systems/; the skill generic-kb-system-learn learns it",
                                               WHSE.replace(" (target)", "")])  # a name alone, in any case, and no role: no brackets

    def test_a_domain_that_names_no_system(self) -> None:
        self.assertEqual([line for line in self.lines("Sales") if line.startswith("system")], [NO_SYSTEM])

    def test_systems_in_a_form_that_is_not_read(self) -> None:
        """They are named, so the sheet does not say that none is."""
        path = self.kb / "domains" / "Orders" / "domain.yaml"
        head = path.read_text(encoding="utf-8").partition("systems:")[0]
        unread = "system: `systems:` of domain.yaml has an entry that cannot be read (harness kb check)"
        for written, lines in (("systems: ORDS\n", [unread]), ("systems:\n  - code: ORDS\n    role: processing\n", [unread]), ("systems:\n  ORDS: processing\n", [unread]),
                               ("systems:\n  - name: WHSE\n    role: target\n  - code: ORDS\n", [WHSE, unread])):
            path.write_text(head + written, encoding="utf-8")
            self.assertEqual(self.system_lines(), lines, written)

    def test_a_system_with_no_server(self) -> None:
        self.facts("EMPTY", [], name="Nothing yet.")
        self.name_systems("EMPTY")
        self.assertEqual(self.system_lines(), ["system: EMPTY Nothing yet. No server is recorded; harness kb system EMPTY"])

    def test_two_servers_in_one_environment_and_six_connections(self) -> None:
        self.facts("MANY", [{"env": "dev", "name": "A1", "services": [{"connections": [f"c{n}" for n in range(6)]}]}, {"env": "dev", "name": "A2", "services": []}])
        self.name_systems("MANY")
        self.assertEqual(self.system_lines(), ["system: MANY A system. dev A1: c0, c1, c2, +3 more \u00b7 dev A2: no connection; harness kb system MANY"])

    def test_a_system_json_that_is_not_json(self) -> None:
        (self.kb / "systems" / "ords" / "system.json").write_text("{ broken", encoding="utf-8")
        self.assertEqual(self.system_lines(), ["system: ORDS: system.json cannot be read (harness kb check)", WHSE])

    def test_more_systems_than_the_sheet_shows(self) -> None:
        self.name_systems("ORDS", "WHSE", "A", "B", "C")
        found = self.system_lines()
        self.assertEqual(len(found), kbdomain.SHOWN + 1)
        self.assertEqual(found[-1], "system: 2 more not shown; harness kb system")
        self.assertLessEqual(len(self.lines()), kbdomain.LINES)

    def test_very_long_names_and_many_servers_keep_the_line_short(self) -> None:
        long = "x" * 3000
        servers = [{"env": env, "name": f"{env}{n}{long}", "services": [{"connections": [f"{env}{n}-{at}-{long}" for at in range(6)]}]}
                   for env in ("dev", "ist", "qat", "prod") for n in range(20)]
        self.facts("LONG", servers, name=long)
        self.spec(systems=f"systems:\n  - name: LONG\n    role: {long}\n  - name: {long}\n")
        found = self.system_lines()
        self.assertTrue(all(len(line) < 450 for line in found), [len(line) for line in found])
        self.assertIn("more \u00b7 prod prod19", found[0])
        self.assertTrue(found[0].endswith("; harness kb system LONG"), found[0])

    def test_a_system_named_twice_is_one_line_with_both_roles(self) -> None:
        self.spec(systems="systems:\n  - name: ORDS\n    role: source\n  - name: ords\n    role: target\n  - name: ORDS\n    role: source\n  - WHSE\n")
        self.assertEqual(self.system_lines(), [ORDS.replace("(processing)", "(source, target)"), WHSE.replace(" (target)", "")])

    def test_a_name_that_is_only_the_code_is_not_said_twice(self) -> None:
        self.facts("SAME", [], name="same")
        self.name_systems("SAME")
        self.assertEqual(self.system_lines(), ["system: SAME. No server is recorded; harness kb system SAME"])

    def test_a_long_name_shows_that_it_was_cut(self) -> None:
        self.facts("CUT", [], name="Orders platform for the retail stores in the north region.")
        self.name_systems("CUT")
        self.assertEqual(self.system_lines(), ["system: CUT Orders platform for the retail stores.... No server is recorded; harness kb system CUT"])

    def test_a_code_too_long_for_the_line_is_not_put_cut_into_the_command(self) -> None:
        code = "orders-reporting-and-reconciliation-platform"
        self.facts(code, [])
        self.name_systems(code)
        self.assertEqual(self.system_lines(), ["system: orders-reporting-and-reconciliation-p... A system. No server is recorded; harness kb system"])

    def test_a_domain_yaml_with_a_byte_order_mark_still_names_its_systems(self) -> None:
        path = self.orders / "domain.yaml"
        path.write_text(path.read_text(encoding="utf-8"), encoding="utf-8-sig")  # what an editor on Windows may write
        self.assertEqual(self.system_lines(), [ORDS, WHSE])

    def test_a_long_line_shows_one_connection_of_each_server(self) -> None:
        self.facts("WIDE", [{"env": env, "name": f"SERVER-{env}", "services": [{"connections": [f"orders-{env}-reporting-connection-{n}" for n in range(3)]}]} for env in ("dev", "ist", "qat", "prod")])
        self.name_systems("WIDE")
        line = self.system_lines()[0]
        self.assertIn("prod SERVER-prod: orders-prod-reporting-connection-0, +2 more;", line)
        self.assertLessEqual(len(line), kbdomain.SYSTEM_CHARS)

    def test_no_process_is_started(self) -> None:
        boom = AssertionError("a process was started")
        with mock.patch.object(connections, "listed", side_effect=boom), mock.patch.object(subprocess, "run", side_effect=boom), mock.patch.object(subprocess, "Popen", side_effect=boom), mock.patch.object(gitread, "listing", side_effect=boom):
            self.assertEqual(self.lines(), self.expected())
            self.assertIn("harness kb domain Orders", kbdomain.pointer(self.root, ["Orders"]))

    def test_the_pointer_names_the_known_domains(self) -> None:
        said = kbdomain.pointer(self.root, ["orders", "nope", "Sales"])
        self.assertIn("`harness kb domain Orders`, `harness kb domain Sales`.", said)
        self.assertNotIn("nope", said)
        self.assertEqual(kbdomain.pointer(self.root, ["nope"]), "")
        self.assertEqual(kbdomain.pointer(self.root, []), "")


@unittest.skipUnless(GIT, "git is not installed")
class CommandTests(SessionCase):
    def setUp(self) -> None:
        english(self)  # before the base: `self.env` of the command line is a copy of the environment
        super().setUp()
        self.kb = sample_kb(self.root)

    def new(self, name: str, *extra: str) -> dict:
        return self.run_cli("task", "new", name, "--kind", "qa", "--session-id", "sess-main", *extra)

    def test_kb_domain(self) -> None:
        found = self.cli_json("kb", "domain", "Orders")
        self.assertEqual(found["domain"], "Orders")
        self.assertEqual(found["lines"][4:], [ORDS, WHSE])
        self.assertIn("Orders, Sales", self.refused("kb", "domain", "nope"))

    def test_set_domain_answers_with_the_sheets(self) -> None:
        self.new("job-one")
        found = self.cli_json("task", "set-domain", "--task", "job-one", "orders", "Sales")
        self.assertEqual([sorted(item) for item in found["overview"]], [["domain", "lines", "what"]] * 2)
        self.assertEqual([item["domain"] for item in found["overview"]], ["Orders", "Sales"])
        self.assertEqual(found["overview"][0]["lines"], kbdomain.sheet(self.root, "Orders")["lines"])
        self.assertEqual(found["overview"][0]["lines"][-2:], [ORDS, WHSE])

    def test_task_new_with_a_domain_answers_with_the_sheet(self) -> None:
        found = self.new("job-two", "--domain", "Orders")
        self.assertEqual([item["domain"] for item in found["overview"]], ["Orders"])
        self.assertTrue(found["overview"][0]["lines"])

    def test_a_task_opened_again_is_pointed_to_the_sheet(self) -> None:
        self.new("job-with", "--domain", "Orders")
        self.new("job-none")
        self.prompt("start", "sess-two")
        said = self.run_cli("task", "open", "job-with", "--session-id", "sess-two")["next"]
        self.assertIn("`harness kb domain Orders`", said)
        self.prompt("start", "sess-three")
        said = self.run_cli("task", "open", "job-none", "--session-id", "sess-three")["next"]
        self.assertNotIn("kb domain", said)
        self.assertIn("task set-domain --task job-none", said)

    def test_a_broken_domain_yaml_does_not_fail_set_domain(self) -> None:
        (self.kb / "domains" / "Orders" / "domain.yaml").write_text("\tbroken\n", encoding="utf-8")
        self.new("job-one")
        found = self.cli_json("task", "set-domain", "--task", "job-one", "Orders", "Sales")
        self.assertEqual(found["domains"], ["Orders", "Sales"])
        broken, fine = found["overview"]
        self.assertEqual((broken["domain"], broken["what"], len(broken["lines"])), ("Orders", "", 1))
        self.assertIn("domain.yaml cannot be read", broken["lines"][0])
        self.assertTrue(fine["lines"])


if __name__ == "__main__":
    unittest.main()
