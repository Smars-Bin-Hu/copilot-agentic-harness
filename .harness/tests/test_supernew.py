"""1.9.18: what the super agent presets on a `new` proposal (`supernew.py`): the shapes it takes, each value judged by the New task form's own checks, and what the card's Create fills in."""

from __future__ import annotations

import json
import unittest

import support  # noqa: F401 - puts the engine on the path
from support import use_packs
from taskcase import NAME, TaskCase
from test_chatnew import add_domains

from modules.task import superact, supernew


def by_key(presets):
    return [(one["key"], one["value"], one.get("ok"), bool(one.get("why"))) for one in presets]


class ShapeTests(unittest.TestCase):
    def test_no_preset_keys_give_no_presets_and_the_proposal_is_as_before(self) -> None:
        found = superact.check([{"kind": "new", "name": "a-b", "task_kind": "dev", "text": "x"}], [])[0]
        self.assertTrue(found["ok"])
        self.assertNotIn("presets", found)

    def test_each_value_is_one_entry_in_the_cards_order_and_a_bad_shape_is_one_bad_entry(self) -> None:
        item = {"kind": "new", "name": "a-b", "task_kind": "design", "text": "x", "lang": "zh", "settings": {"autorun": True, "credits": 30, "workers": 2, "writes": ["Walk-Dev"], "review": 2},
                "links": ["ado:303209", "ado:303209"], "domains": ["Sales", 3], "source": "old-task", "title": "Redesign"}
        found = superact.check([item], [])[0]
        self.assertTrue(found["ok"])
        self.assertEqual([(k, v) for k, v, _ok, _why in by_key(found["presets"])],
                         [("source", "old-task"), ("domain", "Sales"), ("domain", None), ("link", "ado:303209"), ("title", "Redesign"), ("lang", "zh"), ("write", "walk-dev"),
                          ("review", 2), ("workers", 2), ("credits", 30), ("autorun", True)])
        self.assertEqual(found["presets"][2]["why"], "shape")

    def test_defaults_are_not_presets_and_wrong_types_are_bad(self) -> None:
        self.assertEqual(supernew.of({"settings": {"review": 0, "workers": 1, "credits": None, "autorun": False}}), [])
        bad = supernew.of({"source": "", "lang": "fr", "settings": {"workers": "2", "autorun": "yes", "writes": "walk-dev"}, "links": [], "title": 5})
        self.assertTrue(bad)
        self.assertTrue(all(one["ok"] is False and one["why"] == "shape" for one in bad))
        self.assertEqual(supernew.of({"settings": "on"}), [{"key": "settings", "value": None, "ok": False, "why": "shape"}])

    def test_long_lists_are_one_bad_entry(self) -> None:
        self.assertEqual(by_key(supernew.of({"links": [f"ado:{n}" for n in range(supernew.MAX_EACH + 1)]})), [("link", None, False, True)])


class JudgeTests(TaskCase):
    def setUp(self) -> None:
        super().setUp()
        self.new()
        add_domains(self.root, "Sales")
        use_packs(self.root, "sqlserver", "ado")
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {
            "walk-dev": {"type": "sqlserver", "env": "dev", "host": "localhost", "port": "14332", "auth": "sql"},
            "orders-qat": {"type": "sqlserver", "env": "qat", "host": "localhost", "port": "14330", "auth": "sql"}}}), encoding="utf-8")

    def judged(self, item, kind="design"):
        return supernew.judge(self.root, supernew.of(item), kind)

    def test_good_values_pass_and_the_form_gets_them_as_its_preset_takes_them(self) -> None:
        found = self.judged({"source": NAME, "domains": ["sales"], "links": ["ado:303209"], "title": "Redesign", "lang": "zh",
                             "settings": {"writes": ["walk-dev"], "review": 2, "workers": 2, "credits": 30, "autorun": True}})
        self.assertTrue(all(one["ok"] for one in found), found)
        self.assertEqual(supernew.form(found), {"source": NAME, "display": "Redesign", "lang": "zh", "domains": ["Sales"],
                                                "settings": {"writes": ["walk-dev"], "tickets": ["ado:303209"], "review": 2, "workers": 2, "credits": 30, "autorun": True}})

    def test_a_value_the_form_refuses_has_the_forms_words_and_is_left_out_the_rest_still_go(self) -> None:
        found = self.judged({"source": "no-such-task", "domains": ["Nowhere", "Sales"], "links": ["ado:1", "bad link"], "settings": {"writes": ["orders-qat", "nope", "walk-dev"], "review": 99, "workers": 99}})
        bad = {(one["key"], one["value"]) for one in found if not one["ok"]}
        self.assertEqual(bad, {("source", "no-such-task"), ("domain", "Nowhere"), ("link", "bad link"), ("write", "orders-qat"), ("write", "nope"), ("review", 99), ("workers", 99)})
        self.assertTrue(all(isinstance(one.get("why"), str) and one["why"] and one["why"] != "shape" for one in found if not one["ok"]))
        self.assertEqual(supernew.form(found), {"domains": ["Sales"], "settings": {"writes": ["walk-dev"], "tickets": ["ado:1"]}})

    def test_a_kb_task_may_name_a_domain_the_knowledge_base_has_no_folder_for(self) -> None:
        self.assertTrue(self.judged({"domains": ["newdomain"]}, kind="kb")[0]["ok"])
        self.assertFalse(self.judged({"domains": ["newdomain"]}, kind="dev")[0]["ok"])

    def test_a_check_that_fails_does_not_pass(self) -> None:
        from unittest import mock
        with mock.patch("modules.task.chatnew.known_names", side_effect=RuntimeError("boom")):
            found = self.judged({"source": NAME})
        self.assertEqual((found[0]["ok"], found[0]["why"]), (False, "refused"))


if __name__ == "__main__":
    unittest.main()


class OptionsLineTests(TaskCase):
    """What Super is told it may preset (`supercontext.new_options`, in the stable block)."""

    def test_the_line_lists_domains_openable_connections_and_ticket_types_and_is_in_the_stable_block(self) -> None:
        from modules.task import supercontext
        self.assertEqual(supercontext.new_options(self.root), "")
        add_domains(self.root, "Sales")
        use_packs(self.root, "sqlserver", "ado")
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {
            "walk-dev": {"type": "sqlserver", "env": "dev", "host": "localhost", "port": "14332", "auth": "sql"},
            "orders-qat": {"type": "sqlserver", "env": "qat", "host": "localhost", "port": "14330", "auth": "sql"}}}), encoding="utf-8")
        line = supercontext.new_options(self.root)
        self.assertTrue(line.startswith("\nNew task options: knowledge base domains: Sales; connections it may open for writes: "), line)
        self.assertIn("walk-dev", line)
        self.assertNotIn("orders-qat", line)  # QAT not read-only: it cannot be opened, so it is not offered
        self.assertIn("ticket types: ado", line)
        stable = supercontext.stable_text(self.root, set(), set(), set())
        self.assertIn("New task options:", stable)
        self.assertTrue(supercontext.fingerprint(stable))  # a change of the options makes the chat be told again


class RuleTests(unittest.TestCase):
    """2026-12-18: the person asked the super agent to fill the New task form as far as it can tell (the person checks it there), not only what they named."""

    def test_the_agent_fills_domains_links_writes_and_lang_when_it_can_tell(self) -> None:
        from pathlib import Path

        text = (Path(__file__).resolve().parents[2] / ".github" / "agents" / "super.agent.md").read_text(encoding="utf-8")
        self.assertIn("`domains`, `links`, `writes` and `lang` are filled whenever the person's words, the digest or the briefs point at a value", text)
        self.assertIn("`\"lang\": \"en\" | \"zh\"`: the language the person writes to you in", text)
        self.assertIn("When you cannot tell the domain, leave `domains` out: the form then leaves the knowledge base open and the new task's agent asks.", text)
        self.assertNotIn("no `lang` because they wrote Chinese", text)
