"""The domains and the cards of the knowledge base: one definition, the same number in every place that shows it (W5-21).

A domain is a folder with a valid name under `domains/` (`domainskills.domain_folders`); a card is a line of a domain's
`objects/index.jsonl` with an id (`kbstatus.card_rows`). The knowledge base is built with the project's own writers: the
map (`kbmap.build`), a `kb` task (`task new --kind kb --domain`), `kb index` (`kblearn.index`) in the task's `DEV/`, and the
domain folder written back into the knowledge base.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any, Dict, List

from support import make_repo

from core import company, domainskills, kbatlas, kbgraph, kblearn, kbmap, kbstatus, kbstd, readyitems, setup, tasks
from taskcase import TaskCase
from test_kbmap import EXAMPLE, FILES


class CountTests(TaskCase):
    def build_kb(self) -> Path:
        self.kb_path = make_repo(self.repos / "kb", {"README.md": "# kb\n\n| Domain | Status |\n| --- | --- |\n| inventory | planned |\n"})
        make_repo(self.repos / "shop", FILES)
        self.override({"repos_root": str(self.repos), "repos": {"kb": {"knowledge_base": True}}})
        shutil.copytree(EXAMPLE, self.kb_path / "toolkit")
        kbmap.build(self.root)
        (self.kb_path / "domains").mkdir()
        return self.kb_path

    def learned(self, domain: str, ids: List[str], write_back: bool = True) -> Path:
        """A domain learned in a `kb` task with `kb index`, and written back into the knowledge base when asked."""
        self.new("--domain", domain, name=f"learn-{domain}", kind="kb")
        folder = tasks.task_dir(self.root, f"{tasks.TASKS_DIR}/learn-{domain}") / "DEV" / "kb" / "domains" / domain
        folder.mkdir(parents=True)
        (folder / kbstd.DOMAIN_FILE).write_text(f"domain: {domain}\ndescription: {domain}\n", encoding="utf-8")
        kblearn.index(self.root, folder, ids)
        if write_back:
            shutil.copytree(folder, self.kb_path / "domains" / domain)
        return folder

    def places(self) -> Dict[str, Dict[str, Any]]:
        """Every place that says how many domains and cards the knowledge base has, as each computes it."""
        status = kbstatus.status(self.root, True)
        atlas = kbatlas.atlas(self.root)
        held = setup.kb_state(self.root)
        layout = next(item for item in company.layout(self.kb_path) if item["key"] == "domains")
        ready = readyitems.kb_item(self.root, "kb", self.kb_path)
        return {
            "domains": {
                "overview tile (kb status totals)": status["totals"]["domains"],
                "kb status, domains step count": next(step for step in status["steps"] if step["step"] == "domains").get("count", 0),
                "map head (atlas totals)": atlas["totals"]["domains"],
                "map nodes": len(atlas["domains"]),
                "settings / setup guide (kb_state)": held["domains"],
                "setup probe (company.layout)": layout["count"],
                "kb check / Health": kbstd.check(self.root)["domains"],
                "task domain picker (domainskills.domains)": len(domainskills.domains(self.root)),
                "ready item words": ready["detail"],
            },
            "cards": {
                "overview tile (kb status totals)": status["totals"]["cards"],
                "map head (atlas totals)": atlas["totals"]["cards"],
                "map nodes, summed": sum(item["cards"] for item in atlas["domains"]),
            },
        }

    def assert_one(self, found: Dict[str, Any], domains: int, cards: int) -> None:
        words = found["domains"].pop("ready item words")  # "kb · 3 domains · 0 domain skills", in the language of the messages
        self.assertEqual(int(re.findall(r"\d+", words)[0]), domains, words)
        self.assertEqual(set(found["domains"].values()), {domains}, found["domains"])
        self.assertEqual(set(found["cards"].values()), {cards}, found["cards"])

    def test_every_place_gives_the_same_domains_and_cards(self) -> None:
        self.build_kb()
        ids = sorted(kbgraph.need_map(self.root).nodes)
        self.learned("orders", ids[:3])
        self.learned("billing", ids[3:5])
        (self.kb_path / "domains" / "empty").mkdir()  # a domain with no cards yet
        (self.kb_path / "domains" / "bad name").mkdir()  # no domain: the name is not valid (doctor names it)
        (self.kb_path / "domains" / ".hidden").mkdir()
        with (self.kb_path / "domains" / "orders" / kbstd.INDEX_FILE).open("a", encoding="utf-8") as file:
            file.write('{"type": "no id"}\n')  # a bad line is `kb check`'s to report, never a card
        self.learned("returns", ids[5:7], write_back=False)  # still learned in its task: a row on Overview, not in the knowledge base
        status = kbstatus.status(self.root, True)
        self.assertEqual({item["domain"] for item in status["domains"]}, {"billing", "empty", "inventory", "orders", "returns"})  # the rows of Overview and Domains
        self.assertEqual(next(item for item in status["domains"] if item["domain"] == "returns")["cards"], 2)  # its row shows the cards in the task
        self.assert_one(self.places(), domains=3, cards=5)
        self.assertEqual(status["unwritten"], {"planned": 1, "learning": 1, "cards": 2})  # the hover of the Overview tiles: inventory planned, returns in its task with 2 cards
        self.assertEqual(status["totals"]["domains"] + status["unwritten"]["planned"] + status["unwritten"]["learning"], len(status["domains"]))  # tile + hover = the rows

    def test_an_empty_knowledge_base_says_zero_everywhere(self) -> None:
        self.build_kb()
        self.assert_one(self.places(), domains=0, cards=0)
        (self.kb_path / "README.md").write_text("# kb\n", encoding="utf-8")
        self.assertEqual(kbstatus.status(self.root, True)["unwritten"], {"planned": 0, "learning": 0, "cards": 0})  # no such row: no hover line

    def test_a_very_large_domain_is_counted_whole(self) -> None:
        self.build_kb()
        ids = sorted(kbgraph.need_map(self.root).nodes)
        folder = self.learned("orders", ids[:1])
        row = json.loads((folder / kbstd.INDEX_FILE).read_text(encoding="utf-8").splitlines()[0])  # the line `kb index` wrote, for 25,000 objects
        lines = "".join(json.dumps(dict(row, id=f"{row['id']}-{number}")) + "\n" for number in range(25000))
        (self.kb_path / "domains" / "orders" / kbstd.INDEX_FILE).write_text(lines, encoding="utf-8")
        self.assert_one(self.places(), domains=1, cards=25000)


if __name__ == "__main__":
    import unittest

    unittest.main()
