"""`harness kb domain <name>`: the sheet of one domain, and the same sheet in the answers of `task set-domain` and `task new --domain`."""

from __future__ import annotations

import json
import os
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from support import GIT, HarnessTestCase, run_git, sample_kb
from taskcase import SessionCase

from core import gitread, kbdomain, kbstd, messages

SHOP = "shop-release (DEV > IST > PRD)"


def english(case: unittest.TestCase) -> None:
    patched = mock.patch.dict(os.environ, {"HARNESS_LANGUAGE": "en"})
    patched.start()
    case.addCleanup(patched.stop)
    messages.reset()
    case.addCleanup(messages.reset)


def index(rows: list) -> str:
    return "".join(json.dumps({"id": ident, "type": kind, "repo": "shop_db", "sources": [{"path": path, "sha": ""}], "card": f"objects/{kind}.md#{ident}", "level": "verified"}) + "\n"
                   for ident, kind, path in rows)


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

    def expected(self) -> list:
        return ["read first: knowledge-base/domains/Orders/architecture.md; 3 objects: 1 job, 1 sp, 1 table; one card: harness kb show <id>",
                "starts at: job:Orders Nightly",
                f"code: shop_db@main {self.commit}; harness kb stale --domain Orders",
                f"cicd: {SHOP}, deploys 3 of its 3 objects; harness kb cicd shop-release"]

    def spec(self, description: str = "d", entry_points: str = "[]") -> None:
        (self.orders / "domain.yaml").write_text(f"schema_version: 1\ndomain: Orders\ndescription: {description}\nsources: []\nentry_points: {entry_points}\n", encoding="utf-8")

    def test_the_whole_sheet(self) -> None:
        found = kbdomain.sheet(self.root, "Orders")
        self.assertEqual(sorted(found), ["domain", "lines", "next", "what"])
        self.assertEqual(found["domain"], "Orders")
        self.assertEqual(found["what"], "Loads the orders of the shop every night and hands the ready ones to the warehouse.")
        self.assertEqual(found["lines"], self.expected())

    def test_a_domain_without_entry_points(self) -> None:
        self.assertEqual(self.lines("Sales"), ["read first: knowledge-base/domains/Sales/architecture.md; 1 objects: 1 table; one card: harness kb show <id>",
                                               f"code: shop_db@main {self.commit}; harness kb stale --domain Sales",
                                               f"cicd: {SHOP}, deploys 1 of its 1 objects; harness kb cicd shop-release"])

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
        self.assertEqual(self.lines(), self.expected()[:3])

    def test_objects_that_no_pipeline_deploys(self) -> None:
        (self.orders / "objects" / "index.jsonl").write_text(index([("table:Shop.dbo.orders", "table", "docs/a.md")]), encoding="utf-8")
        self.assertFalse([line for line in self.lines() if line.startswith("cicd")])

    def test_a_step_that_is_off_deploys_nothing(self) -> None:
        steps = self.kb / "cicd" / "shop-release" / "steps.jsonl"
        steps.write_text("".join(json.dumps({**json.loads(line), "off": True}) + "\n" for line in steps.read_text(encoding="utf-8").splitlines()), encoding="utf-8")
        self.assertEqual(self.lines(), self.expected()[:3])

    def test_no_entry_points(self) -> None:
        self.spec()
        self.assertFalse([line for line in self.lines() if line.startswith(("starts at", "code"))])

    def test_an_empty_index(self) -> None:
        (self.orders / "objects" / "index.jsonl").write_text("", encoding="utf-8")
        self.assertEqual(self.lines(), ["read first: knowledge-base/domains/Orders/architecture.md", *self.expected()[1:3]])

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
        self.assertTrue(found["lines"][1].endswith("+5 more"))
        self.assertTrue(all(len(line) < 450 for line in found["lines"]), [len(line) for line in found["lines"]])

    def pipeline(self, name: str, stages: list, steps: int = 1, glob: str = "shop_db/Shop/**") -> None:
        folder = self.kb / "cicd" / name
        folder.mkdir(parents=True)
        (folder / "pipeline.json").write_text(json.dumps({"stages": [{"name": stage, "steps": "own" if not at else f"same as {stages[0]}"} for at, stage in enumerate(stages)]}), encoding="utf-8")
        (folder / "steps.jsonl").write_text("".join(json.dumps({"stage": stages[0], "n": str(n), "step": f"s{n}", "deploys": [glob]}) + "\n" for n in range(1, steps + 1)), encoding="utf-8")

    def test_many_pipelines_and_stages(self) -> None:
        for n in range(4):
            self.pipeline(f"extra-{n}", ["DEV", "IST", "QAT", "PRD"], glob="shop_db/Shop/Tables/orders.sql")
        line = self.lines()[-1]
        self.assertEqual(line, f"cicd: {SHOP}, deploys 3 of its 3 objects; extra-0 (DEV > IST > +1 more > PRD), deploys 1 of its 3 objects; "
                               "extra-1 (DEV > IST > +1 more > PRD), deploys 1 of its 3 objects; +2 more; harness kb cicd <pipeline>")

    def test_a_pipeline_of_an_unexpected_form_is_named(self) -> None:
        folder = self.kb / "cicd" / "odd"
        folder.mkdir()
        (folder / "pipeline.json").write_text(json.dumps({"stages": [{"name": "DEV"}, {"name": "IST", "steps": "as DEV", "differs": [{"is": "added", "n": "\u00b2"}]}]}), encoding="utf-8")
        (folder / "steps.jsonl").write_text(json.dumps({"stage": "DEV", "n": "1", "step": "s"}) + "\n", encoding="utf-8")
        line = self.lines()[-1]
        self.assertIn("deploys 3 of its 3 objects", line)
        self.assertIn("odd cannot be read (harness kb check)", line)

    def test_a_big_domain_gives_a_sheet_of_the_same_size(self) -> None:
        rows = [(f"sp:Shop.dbo.p{n}", f"type{n % 7}", f"Shop/Procs/p{n}.sql") for n in range(5000)]
        (self.orders / "objects" / "index.jsonl").write_text(index(rows), encoding="utf-8")
        self.spec("d " * 500, json.dumps([f"job:j{n}" for n in range(200)]))
        for n in range(10):
            self.pipeline(f"big-{n}", ["DEV", "IST", "PRD"], steps=60, glob=f"shop_db/Shop/**/p{n}*.sql")
        found = kbdomain.sheet(self.root, "Orders")
        self.assertEqual(len(found["lines"]), 3)  # read first, starts at, cicd (no sources)
        self.assertLessEqual(len(found["lines"]), kbdomain.LINES)
        self.assertTrue(all(len(line) < 450 for line in found["lines"]), found["lines"])
        self.assertIn("5000 objects: ", found["lines"][0])
        self.assertIn("+4 more", found["lines"][0])
        self.assertIn("+197 more", found["lines"][1])
        self.assertIn("big-1 (DEV > IST > PRD), deploys 1111 of its 5000 objects", found["lines"][2])
        self.assertIn("+8 more; harness kb cicd <pipeline>", found["lines"][2])

    def test_no_process_is_started(self) -> None:
        boom = AssertionError("a process was started")
        with mock.patch.object(subprocess, "run", side_effect=boom), mock.patch.object(subprocess, "Popen", side_effect=boom), mock.patch.object(gitread, "listing", side_effect=boom):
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
        self.assertEqual(len(found["lines"]), 4)
        self.assertIn("Orders, Sales", self.refused("kb", "domain", "nope"))

    def test_set_domain_answers_with_the_sheets(self) -> None:
        self.new("job-one")
        found = self.cli_json("task", "set-domain", "--task", "job-one", "orders", "Sales")
        self.assertEqual([sorted(item) for item in found["overview"]], [["domain", "lines", "what"]] * 2)
        self.assertEqual([item["domain"] for item in found["overview"]], ["Orders", "Sales"])
        self.assertEqual(found["overview"][0]["lines"], kbdomain.sheet(self.root, "Orders")["lines"])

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
