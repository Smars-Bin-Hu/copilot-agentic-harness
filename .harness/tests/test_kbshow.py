"""`harness kb show`: one object of the knowledge base in one answer, and that the read is counted."""

from __future__ import annotations

import json
import os
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from support import HarnessTestCase, make_repo

from core import kbreads, kbshow, kbstd, messages
from core.events import HookEvent

CARDS = """# sp

## sp:Shop.dbo.load_orders

- What: loads the orders

```sql
## not a heading
```

### Traps

Runs twice.

## `sp:Shop.dbo.load_all`

- What: all
"""
DOMAIN = """schema_version: 1
domain: orders
open_questions:
  - id: q-1
    object: "sp:shop.dbo.load_orders"
    level: unknown
    note: Which rules are active
    how: 'In PROD: SELECT id FROM #rules WHERE name = ''a'''
  - id: q-2
    object: sp:Shop.dbo.load_orders
    note: Who reads it
    declined: nobody knows
  - id: q-3
    object: sp:Shop.dbo.load_all
    note: other
"""


class Show(HarnessTestCase):
    def setUp(self) -> None:
        super().setUp()
        english = mock.patch.dict(os.environ, {"HARNESS_LANGUAGE": "en"})
        english.start()
        messages.reset()  # an earlier test file may have left the language of the process at zh
        self.addCleanup(messages.reset)
        self.addCleanup(english.stop)
        repos = self.root / "repos"
        self.repo = repos / "shop_db"
        make_repo(self.repo, {"a/load orders.sql": "one", "a/all.sql": "two"})
        (self.root / ".harness" / "policies").mkdir(parents=True, exist_ok=True)
        (self.root / ".harness" / "policies" / "target.override.json").write_text(json.dumps({"repos_root": str(repos)}), encoding="utf-8")
        self.folder = self.root / "knowledge-base" / "domains" / "orders"
        (self.folder / "objects").mkdir(parents=True)
        (self.folder / "domain.yaml").write_text(DOMAIN, encoding="utf-8")
        (self.folder / "objects" / "sp.md").write_text(CARDS, encoding="utf-8")
        self.rows = [self.row("sp:Shop.dbo.load_orders", "a/load orders.sql"), self.row("sp:Shop.dbo.load_all", "a/all.sql"),
                     {"id": "family:rules", "type": "family", "pattern": "dbo.run_rule_<n>", "members": 40, "card": "objects/sp.md#family:rules", "level": "supported"}]
        self.write()

    def row(self, ident: str, path: str) -> dict:
        sha = subprocess.run(["git", "-C", str(self.repo), "rev-parse", f"HEAD:{path}"], capture_output=True, text=True, check=True).stdout.strip()
        return {"id": ident, "type": "sp", "name": ident.split(".", 1)[1], "repo": "shop_db", "sources": [{"path": path, "sha": sha}], "card": f"objects/sp.md#{ident}", "level": "verified"}

    def write(self) -> None:
        (self.folder / "objects" / "index.jsonl").write_text("".join(json.dumps(row) + "\n" for row in self.rows), encoding="utf-8")

    def show(self, *names: str, domain: str = "") -> dict:
        return kbshow.show(self.root, list(names), domain)

    def test_one_object_whole(self) -> None:
        found = self.show("sp:Shop.dbo.load_orders")["objects"][0]
        self.assertEqual((found["domain"], found["source_is"], found["sources"]), ("orders", "current", ["shop_db/a/load orders.sql"]))
        self.assertEqual(found["card"], "knowledge-base/domains/orders/objects/sp.md#sp:Shop.dbo.load_orders")
        self.assertTrue(found["text"].startswith("- What: loads the orders"))
        self.assertTrue(found["text"].endswith("Runs twice."))  # its own section whole, the code block and the smaller heading too, and nothing of the next card
        self.assertEqual(found["open_questions"], [{"id": "q-1", "level": "unknown", "note": "Which rules are active", "how": "In PROD: SELECT id FROM #rules WHERE name = 'a'"}])  # not the refused one, not another object's

    def test_by_name(self) -> None:
        for name in ("SP:shop.DBO.load_orders", "Shop.dbo.load_orders", "dbo.load_orders", "load_orders", "`load_orders`", "oad_ord"):
            self.assertEqual([item["id"] for item in self.show(name)["objects"]], ["sp:Shop.dbo.load_orders"], name)
        self.assertEqual(self.show("dbo.run_rule_12")["objects"][0]["id"], "family:rules")
        found = self.show("load")
        self.assertEqual((found["objects"], found["several"][0]["total"], found["several"][0]["ids"]), ([], 2, {"sp:Shop.dbo.load_orders": "orders", "sp:Shop.dbo.load_all": "orders"}))

    def test_an_id_of_the_answer_is_asked_as_it_stands(self) -> None:
        """An agent copied `sp:Shop.dbo.load_orders (Orders)` out of the answer, was told there is no such card, and searched the files."""
        stock = self.folder.parent / "stock"
        (stock / "objects").mkdir(parents=True)
        (stock / "domain.yaml").write_text("schema_version: 1\ndomain: stock\n", encoding="utf-8")
        rows = [self.row("sp:Shop.dbo.load_orders", "a/load orders.sql"), {**self.row("sp:Shop.dbo.load_all", "a/all.sql"), "id": "sp:Stock.dbo.load_orders"}]
        (stock / "objects" / "index.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        ids = self.show("load_orders")["several"][0]["ids"]
        self.assertEqual(ids, {"sp:Shop.dbo.load_orders": "orders, stock", "sp:Stock.dbo.load_orders": "stock"})
        for ident in ids:
            self.assertEqual({item["id"] for item in self.show(ident)["objects"]}, {ident})

    def test_more_objects_than_are_listed(self) -> None:
        """The first 20 ids, each with all its domains, and how many there are."""
        rows = [{**self.rows[0], "id": f"sp:D{number:02}.dbo.load"} for number in range(25)]
        for name, held in (("a", rows), ("b", rows[:1])):
            folder = self.folder.parent / name / "objects"
            folder.mkdir(parents=True)
            (folder.parent / "domain.yaml").write_text(f"schema_version: 1\ndomain: {name}\n", encoding="utf-8")
            (folder / "index.jsonl").write_text("".join(json.dumps(row) + "\n" for row in held), encoding="utf-8")
        found = self.show("dbo.load")["several"][0]
        self.assertEqual((found["total"], len(found["ids"]), found["ids"]["sp:D00.dbo.load"], found["ids"]["sp:D19.dbo.load"]), (25, 20, "a, b", "a"))

    def test_several_names_and_one_that_is_not_there(self) -> None:
        found = self.show("load_all", "nope", "load_orders")
        self.assertEqual(([item["id"] for item in found["objects"]], found["no_card"]), (["sp:Shop.dbo.load_all", "sp:Shop.dbo.load_orders"], ["nope"]))
        for names, domain, words in ((["nope"], "", "No card of nope"), ([""], "", "No card of"), (["load_all"], "sales", "No domain")):
            with self.assertRaisesRegex(kbstd.KbError, words):
                self.show(*names, domain=domain)

    def test_a_source_that_changed_is_said(self) -> None:
        self.rows[0]["sources"][0]["sha"] = "0" * 40
        self.rows[1]["sources"][0]["path"] = "a/gone.sql"
        self.write()
        found = self.show("load_orders", "load_all")
        self.assertEqual([item["source_is"] for item in found["objects"]], ["changed", "gone"])
        self.assertIn("read the source before relying", found["next"])
        self.rows[0]["sources"][0].pop("sha")
        self.rows[1]["repo"] = "not_here"
        self.write()
        self.assertEqual([item["source_is"] for item in self.show("load_orders", "load_all")["objects"]], ["unstamped", "unknown"])

    def test_a_card_that_is_not_there(self) -> None:
        for card in ("objects/sp.md#sp:other", "objects/none.md#x", "../../../../.harness/policies/target.override.json", "", None):
            self.rows[0]["card"] = card
            self.write()
            found = self.show("sp:Shop.dbo.load_orders")["objects"][0]
            self.assertNotIn("repos_root", found["text"])
            if card != "":  # an empty card is looked for by the id: no file, no text
                self.assertNotIn("card", found)

    def test_a_long_card_is_cut_and_says_so(self) -> None:
        (self.folder / "objects" / "sp.md").write_text("## sp:Shop.dbo.load_all\n" + "line\n" * 1000, encoding="utf-8")
        found = self.show("load_all")["objects"][0]
        self.assertEqual(found["text"].count("line"), kbshow.CARD_LINES)
        self.assertIn("of 1000 lines", found["text_cut"])

    def test_an_object_of_shared(self) -> None:
        shared = self.root / "knowledge-base" / "shared"
        shared.mkdir()
        (shared / "calendar.md").write_text("# c\n\n## table:Shop.dbo.calendar\n\nOne row a day.\n", encoding="utf-8")
        found = self.show("calendar")["objects"][0]
        self.assertEqual((found["domain"], found["text"]), ("shared/", "One row a day."))

    def test_the_command_and_that_its_read_is_counted(self) -> None:
        answer = json.dumps(self.show("load_orders"), indent=2)
        event = HookEvent(surface="vscode", event="PostToolUse", session_id="s", cwd=str(self.root), tool_kind="terminal", command=".harness/bin/harness kb show load_orders", tool_response=answer)
        self.assertEqual(kbreads.of_event(self.root, event), ["knowledge-base/domains/orders/objects/sp.md"])
        event.command = "harness kb stale --domain orders"  # lists cards without reading them
        self.assertEqual(kbreads.of_event(self.root, event), [])


if __name__ == "__main__":
    unittest.main()
