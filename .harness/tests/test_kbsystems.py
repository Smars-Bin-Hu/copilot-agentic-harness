"""`systems/` in the knowledge base: `harness kb system` and the form that `kb check` checks."""

from __future__ import annotations

import json
import os
import shutil
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from kbsample import SAMPLE_CONNECTIONS, sample_kb
from support import HarnessTestCase

from core import kbstages, kbstd, kbsystems


class SystemsCase(HarnessTestCase):
    def setUp(self) -> None:
        super().setUp()
        english = mock.patch.dict(os.environ, {"HARNESS_LANGUAGE": "en"})
        english.start()
        self.addCleanup(english.stop)
        self.kb = sample_kb(self.root)
        self.folder = self.kb / "systems"

    def facts(self, code: str = "ords") -> dict:
        return json.loads((self.folder / code / "system.json").read_text(encoding="utf-8"))

    def save(self, facts: Any, code: str = "ords") -> None:
        (self.folder / code / "system.json").write_text(json.dumps(facts, indent=1), encoding="utf-8")

    def card(self, code: str = "ords") -> str:
        return (self.folder / code / "system.md").read_text(encoding="utf-8")

    def write_card(self, text: str, code: str = "ords") -> None:
        (self.folder / code / "system.md").write_text(text, encoding="utf-8")

    def connections(self, extra: dict) -> None:
        (self.root / ".harness" / "policies" / "connections.company.json").write_text(json.dumps({"connections": {**SAMPLE_CONNECTIONS, **extra}}), encoding="utf-8")

    def result(self) -> dict:
        return kbsystems.check_folder(self.root, self.folder)

    def found(self, *parts: str, kind: str = "errors") -> str:
        """One message of `kind` holds every part; returns it."""
        result = self.result()
        for text in result[kind]:
            if all(part in text for part in parts):
                return text
        self.fail(f"no {kind[:-1]} with {parts}: {result}")


class Asking(SystemsCase):
    def test_the_list_has_a_line_per_system(self) -> None:
        self.assertEqual(kbsystems.ask(self.root)["systems"], [
            "ORDS Orders platform: holds the orders databases and runs their nightly loads; dev > ist > qat > prod; domains: Orders",
            "WHSE Warehouse: keeps the stock and takes the orders that are ready to ship; dev > prod; domains: Orders"])
        self.change_name("ORDS")  # a name that is only the code again is not said twice
        self.assertTrue(kbsystems.ask(self.root)["systems"][0].startswith("ORDS: holds"))

    def change_name(self, name: str) -> None:
        facts = self.facts()
        facts["name"] = name
        self.save(facts)

    def test_one_system(self) -> None:
        does = "the orders databases and the agent jobs that load them"
        found = kbsystems.ask(self.root, "ORDS")
        self.assertIn("system.md", found.pop("next"))
        self.assertEqual(found, {
            "system": "ORDS", "name": "Orders platform", "what": "holds the orders databases and runs their nightly loads",
            "from": "knowledge-base/systems/ords/system.json", "card": "knowledge-base/systems/ords/system.md", "domains": ["Orders (processing)"],
            "repos": ["shop_db (or of WHSE: the domains do not tell)"],
            "who_may_get_in": ["DEV and IST: the agent may enter. QAT and PROD: a person only, with an account asked for per incident."],
            "servers": [
                "dev ORDSDEV01, Windows Server 2019 Standard, level verified, deployed to by shop-release DEV",
                f"- sqlserver ordsdev01.example.local:1450; SQL Server 2019; through ords-dev (Orders, DEV), ords-dev-stage (Orders staging, DEV); {does}",
                "- share; through ords-dev-files (ORDS); the folders that incoming files land in",
                "- iis ORDSDEV01:443; no connection: the agent cannot enter; the orders web API; the team does not change it",
                "ist ORDSIST01, Windows Server 2019 Standard, level verified, deployed to by shop-release IST",
                f"- sqlserver ordsist01.example.local:1450; SQL Server 2019; through ords-ist (Orders, IST); {does}",
                "qat ORDSQAT01, level supported",
                f"- sqlserver ORDSQAT01:1450; no connection: the agent cannot enter; {does}",
                "prod ORDSPRD01, level supported, deployed to by shop-release PRD",
                f"- sqlserver ORDSPRD01:1450; no connection: the agent cannot enter; {does}"]})

    def test_a_usual_system_fits_before_the_cut_of_an_agent(self) -> None:
        """An agent asks with `| head -40` or more (seen with a real one, 2026-12-23: the nested form had 84 lines, and PROD and who may get in were cut off)."""
        printed = json.dumps(kbsystems.ask(self.root, "ORDS"), indent=2).splitlines()
        self.assertLessEqual(len(printed), 40)

    def test_a_service_is_one_line(self) -> None:
        facts = self.facts()
        facts["servers"][1]["services"][0].update(what="one\ntwo   three", instance="MAIN")
        self.save(facts)
        self.assertIn("; instance MAIN; SQL Server 2019; through ords-ist (Orders, IST); one two three", kbsystems.ask(self.root, "ORDS", env="ist")["servers"][1])

    def test_a_code_in_another_case(self) -> None:
        self.assertEqual(kbsystems.ask(self.root, "oRdS"), kbsystems.ask(self.root, "ORDS"))

    def test_the_servers_are_in_the_order_of_the_environments(self) -> None:
        facts = self.facts()
        facts["servers"].reverse()
        self.save(facts)
        self.assertEqual([one["env"] for one in self.records()], ["dev", "ist", "qat", "prod"])
        self.assertIn("; dev > ist > qat > prod;", kbsystems.ask(self.root)["systems"][0])

    def records(self, env: str = "", code: str = "ords") -> list:
        return kbsystems.records(self.root, kbsystems.known(self.root)[code], env)

    def test_one_environment(self) -> None:
        found = kbsystems.ask(self.root, "ORDS", env="IST")
        self.assertEqual([line.split(",")[0] for line in found["servers"] if not line.startswith("- ")], ["ist ORDSIST01"])
        self.assertEqual(len(found["who_may_get_in"]), 1)  # the page does not say it by environment: the section comes whole

    def test_who_may_get_in_is_bounded(self) -> None:
        lines = [f"- ENV{n}: " + "w" * 500 for n in range(40)]
        self.write_card("# ORDS\n\ntext\n\n## Who may get in\n\n" + "\n".join(lines) + "\n\n## Traps\n\nNothing known.\n\n## Not known\n\nNothing known.\n")
        said = kbsystems.ask(self.root, "ORDS")["who_may_get_in"]
        self.assertEqual(len(said), kbsystems.WHO_LINES + 1)
        self.assertTrue(all(len(line) <= kbsystems.WHO_CHARS for line in said), said)
        self.assertEqual(said[-1], "+32 more lines in knowledge-base/systems/ords/system.md")
        (self.folder / "ords" / "system.md").unlink()
        self.assertEqual(kbsystems.ask(self.root, "ORDS")["who_may_get_in"], [])

    def test_the_port_of_the_type_and_a_host_without_a_port(self) -> None:
        self.connections({"ords-ist": {"type": "sqlserver", "env": "ist", "host": "ordsist01.example.local"}})
        service = self.records("ist")[0]["services"][0]
        self.assertEqual((service["address"], service["connections"]), ("ordsist01.example.local:1433", ["ords-ist"]))
        facts = self.facts()
        facts["servers"][0]["services"][2] = {"kind": "iis", "host": "api.example.local", "what": "web"}
        self.save(facts)
        self.assertEqual(self.records("dev")[0]["services"][2]["address"], "api.example.local")

    def test_no_record_of_an_environment(self) -> None:
        found = kbsystems.ask(self.root, "whse", env="ist")
        self.assertEqual(found["servers"], [])
        self.assertIn("dev, prod", found["next"])

    def test_wrong_questions(self) -> None:
        for arguments, part in ((("ORDS", "uat"), "dev, ist, qat, prod"), (("shop", ""), "ORDS, WHSE"), (("", "dev"), "ORDS, WHSE")):
            with self.assertRaises(kbstd.KbError) as raised:
                kbsystems.ask(self.root, *arguments)
            self.assertIn(part, str(raised.exception))

    def test_no_system_registered(self) -> None:
        shutil.rmtree(self.folder)
        for code in ("", "ORDS"):
            with self.assertRaises(kbstd.KbError) as raised:
                kbsystems.ask(self.root, code)
            self.assertIn("generic-kb-system-learn", str(raised.exception))

    def test_a_folder_elsewhere(self) -> None:
        copy = self.root / "DEV" / "systems"
        shutil.copytree(self.folder / "whse", copy / "whse")
        self.assertEqual([line.split()[0] for line in kbsystems.ask(self.root, folder=copy)["systems"]], ["WHSE"])
        self.assertEqual(kbsystems.ask(self.root, "whse", folder=copy)["from"], "DEV/systems/whse/system.json")
        with self.assertRaises(kbstd.KbError):
            kbsystems.ask(self.root, folder=self.root / "nowhere")

    def test_of_a_domain_and_its_doors(self) -> None:
        found = kbsystems.of_domain(self.root, self.kb / "domains" / "Orders")
        self.assertEqual([(one["name"], one["role"], one["system"].code) for one in found], [("ORDS", "processing", "ORDS"), ("WHSE", "target", "WHSE")])
        self.assertEqual(kbsystems.of_domain(self.root, self.kb / "domains" / "Sales"), [])
        self.assertEqual(kbsystems.doors(self.root, found[0]["system"])[:2], [{"env": "dev", "server": "ORDSDEV01", "status": "", "connections": ["ords-dev", "ords-dev-stage", "ords-dev-files"]},
                                                                            {"env": "ist", "server": "ORDSIST01", "status": "", "connections": ["ords-ist"]}])

    def test_a_file_that_cannot_be_read_does_not_raise(self) -> None:
        (self.folder / "ords" / "system.json").write_text("{", encoding="utf-8")
        line = kbsystems.ask(self.root)["systems"][0]  # the reason itself: a command to ask for it would read the knowledge base, not the folder of `--path`
        self.assertTrue(line.startswith("ords; domains: Orders; its files cannot be read: system.json is not JSON: "), line)
        found = kbsystems.ask(self.root, "ords")
        self.assertEqual(found["servers"], [])
        self.assertIn("not JSON", found["problems"][0])


class OtherAddresses(SystemsCase):
    """A connection with `other_hosts`: a server name beside the host name. The systems do not repeat them."""

    def setUp(self) -> None:
        super().setUp()
        self.connections({"ords-ist": {**SAMPLE_CONNECTIONS["ords-ist"], "other_hosts": ["db-orders-next.example.local"]}})

    def test_the_server_is_found_by_every_address_of_its_connection(self) -> None:
        for name in ("db-orders-next.example.local", "db-orders-next.example.local,1450", "tcp:DB-ORDERS-NEXT.example.local,1450", "db-orders-next", "ordsist01.example.local", "ORDSIST01"):
            found = kbsystems.ask(self.root, name)
            self.assertEqual([line.split(",")[0] for line in found["servers"] if not line.startswith("- ")], ["ORDS ist ORDSIST01"], name)

    def test_the_answer_names_them_beside_the_address(self) -> None:
        self.assertTrue(kbsystems.ask(self.root, "ORDS", env="ist")["servers"][1].startswith("- sqlserver ordsist01.example.local:1450 (also called db-orders-next.example.local); SQL Server 2019;"))
        self.assertNotIn("also called", " ".join(kbsystems.ask(self.root, "ORDS", env="dev")["servers"]))

    def test_a_stage_that_names_the_other_address_deploys_to_the_registered_server(self) -> None:
        places = kbstages.Places(self.root)
        for text in ("Data Source=db-orders-next.example.local,1450;Initial Catalog=orders", "db-orders-next"):
            self.assertEqual(places.named_in(text), ["ORDSIST01"], text)

    def test_the_check_passes_and_a_name_two_servers_claim_leads_to_none(self) -> None:
        self.assertEqual(self.result()["errors"], [])
        self.connections({name: {**SAMPLE_CONNECTIONS[name], "port": "1450", "other_hosts": "shared.example.local"} for name in ("ords-ist", "whse-dev")})
        with self.assertRaises(kbstd.KbError):
            kbsystems.ask(self.root, "shared.example.local")


class Form(SystemsCase):
    def change(self, change, *parts: str, code: str = "ords", kind: str = "errors") -> str:
        facts = self.facts(code)
        change(facts)
        self.save(facts, code)
        return self.found(*parts, kind=kind)

    def server(self, facts: dict, at: int = 0) -> dict:
        return facts["servers"][at]

    def test_the_sample_is_in_the_form(self) -> None:
        self.assertEqual(self.result(), {"domain": "systems", "objects": 2, "errors": [], "warnings": []})

    def test_the_folder_and_the_code(self) -> None:
        (self.folder / "ords").rename(self.folder / "orders")
        self.found("ORDS: ", "`orders`", "`ords`")

    def test_a_code_of_other_signs(self) -> None:
        self.change(lambda facts: facts.update(code="OR DS"), "OR DS: ", "only letters")

    def test_the_file(self) -> None:
        path = self.folder / "ords" / "system.json"
        for text, part in (("{", "not JSON"), ("[]", "not a JSON object"), (None, "missing")):
            path.write_text(text, encoding="utf-8") if text else path.unlink()
            self.found("ords: ", "system.json", part)

    def test_a_mark_in_front(self) -> None:
        path = self.folder / "ords" / "system.json"
        path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())
        self.assertEqual(self.result()["errors"], [])

    def test_unknown_keys(self) -> None:
        self.change(lambda facts: facts.update(password="x"), "ORDS: ", "`password`", "system.json")
        self.change(lambda facts: self.server(facts).update(account="x"), "`account`", "server 1 (dev ORDSDEV01)")
        self.change(lambda facts: self.server(facts)["services"][0].update(user="x"), "`user`", "service 1 of server 1 (dev ORDSDEV01)")

    def test_no_object_where_a_text_belongs(self) -> None:
        self.change(lambda facts: self.server(facts).update(os={"password": "x"}), "`os`", "is a text")

    def test_required_fields(self) -> None:
        for name in ("code", "name", "what", "servers", "schema_version"):
            facts = self.facts()
            del facts[name]
            self.save(facts)
            self.found(f"`{name}`", "system.json")
            self.save(dict(facts, **{name: ""}))
            self.found(f"`{name}`" if name != "schema_version" else "schema_version")
        self.save(dict(self.facts(), servers={}))

    def test_the_version(self) -> None:
        self.change(lambda facts: facts.update(schema_version=2), "schema_version", "2")

    def test_the_environment_of_a_server(self) -> None:
        self.change(lambda facts: self.server(facts, 3).update(env="uat"), "server 4 (uat ORDSPRD01)", "uat")

    def test_a_server_without_a_name_or_a_service(self) -> None:
        self.change(lambda facts: self.server(facts).update(name=""), "`name`", "server 1")
        self.change(lambda facts: self.server(facts, 1).update(services=[]), "server 2 (ist ORDSIST01)", "no service")

    def test_the_level_and_its_evidence(self) -> None:
        self.change(lambda facts: self.server(facts).update(level="unknown"), "server 1", "`unknown`")
        self.change(lambda facts: self.server(facts).update(level="sure"), "server 1", "`sure`")
        self.change(lambda facts: self.server(facts, 2).pop("evidence"), "server 3 (qat ORDSQAT01)", "evidence")
        self.change(lambda facts: self.server(facts, 3).update(level="inferred", evidence=" "), "server 4", "evidence")

    def test_the_folder_holds_the_two_files_and_nothing_else(self) -> None:
        (self.folder / "ords" / ".DS_Store").write_text("x", encoding="utf-8")
        self.assertEqual(self.result()["errors"], [])
        (self.folder / "ords" / "system.md.new").write_text("placeholder", encoding="utf-8")
        (self.folder / "ords" / "notes").mkdir()
        self.found("ORDS: ", "`notes`, `system.md.new`", "`system.json`", "`system.md`")

    def test_a_kind_is_one_word(self) -> None:
        def kind(value: str):
            return lambda facts: self.server(facts, 3)["services"][0].update(kind=value)
        for value in ("Server=ordsprd01;User Id=sa;Password=Hunter2!", "sql server", "sqlserver:1450"):
            text = self.change(kind(value), "`kind`", "server 4 (prod ORDSPRD01)")
            self.assertNotIn("Hunter2", text)
        for value in ("sqlserver", "sftp", "file-share", "iis_10"):
            facts = self.facts()
            kind(value)(facts)
            self.save(facts)
            self.assertEqual(self.result()["errors"], [], value)

    def test_a_host_is_a_name_and_nothing_else(self) -> None:
        def host(value: str):
            return lambda facts: self.server(facts, 2)["services"][0].update(host=value)
        for value in ("sa:hunter2@ordsqat01", "ordsqat01:1450", "ordsqat01/share", "ords qat"):
            text = self.change(host(value), "`host`", "server 3 (qat ORDSQAT01)")
            self.assertNotIn("hunter2", text)
        for value in ("ordsqat01.example.local", "10.20.30.40", "ORDS-QAT_01"):
            facts = self.facts()
            host(value)(facts)
            self.save(facts)
            self.assertEqual(self.result()["errors"], [], value)

    def test_evidence_does_not_point_into_the_task(self) -> None:
        for path in ("RUNS/DEV/ords-dev-server.txt", ".workspace/sandbox/tasks/learn/RUNS/a.txt", "RUNS\\DEV\\a.txt"):
            self.change(lambda facts: self.server(facts).update(evidence=f"read through ords-dev (saved in {path})"), "`evidence`", "server 1", "file of the task", f"(`{path}`)")
        facts = self.facts()
        self.server(facts).update(evidence="SERVERPROPERTY through ords-dev; the runs/outputs were looked at")
        self.save(facts)
        self.assertEqual([text for text in self.result()["errors"] if "file of the task" in text], [])

    def test_a_server_twice(self) -> None:
        self.change(lambda facts: facts["servers"].append(dict(self.server(facts, 3))), "server 5 (prod ORDSPRD01)", "twice")

    def test_connections_and_kind(self) -> None:
        self.change(lambda facts: self.server(facts)["services"][0].update(kind="sqlserver"), "service 1 of server 1", "both")
        self.change(lambda facts: self.server(facts)["services"].append({"what": "x"}), "service 4 of server 1", "neither")

    def test_host_and_port_are_not_written_with_connections(self) -> None:
        self.change(lambda facts: self.server(facts)["services"][0].update(host="a", port=1), "`host`", "service 1 of server 1")
        self.found("`port`", "service 1 of server 1")

    def test_a_service_with_no_connection_says_what_it_is_for(self) -> None:
        self.change(lambda facts: self.server(facts)["services"][2].pop("what"), "`what`", "service 3 of server 1")

    def test_a_version_holds_a_number(self) -> None:
        self.change(lambda facts: self.server(facts)["services"][0].update(version="SQL Server"), "`version`", "`SQL Server`", "no version number", "service 1 of server 1")

    def test_a_version_left_from_the_template_is_one_error_not_two(self) -> None:
        self.change(lambda facts: self.server(facts)["services"][0].update(version="<product and main version>"), "from the template")
        self.assertEqual([text for text in self.result()["errors"] if "no version number" in text], [])

    def test_ports(self) -> None:
        for port in (0, 65536, "443", True, None):
            self.change(lambda facts: self.server(facts)["services"][2].update(port=port), "port", json.dumps(port), "service 3 of server 1")

    def test_a_connection_that_is_not_there(self) -> None:
        self.change(lambda facts: self.server(facts)["services"][0]["connections"].append("ords-nope"), "`ords-nope`", "not in the connections", "service 1 of server 1")
        self.assertIn("ords-nope (not in the connections)", kbsystems.ask(self.root, "ORDS")["servers"][1])

    def test_a_connection_of_another_environment(self) -> None:
        self.change(lambda facts: self.server(facts)["services"][1].update(connections=["ords-ist"]), "`ords-ist`", "environment ist", "server 1")

    def test_connections_of_two_types(self) -> None:
        self.change(lambda facts: self.server(facts)["services"][0]["connections"].append("ords-dev-files"), "`ords-dev-files`", "type netdrive", "`ords-dev`")

    def test_connections_of_two_addresses(self) -> None:
        for name, value in (("host", "other.example.local"), ("port", "1451")):
            self.connections({"ords-dev-stage": {**SAMPLE_CONNECTIONS["ords-dev-stage"], name: value}})
            self.found("`ords-dev-stage`", f"the {name} {value}", "`ords-dev`")

    def test_a_connection_named_by_two_services(self) -> None:
        self.change(lambda facts: self.server(facts)["services"].append({"connections": ["ords-dev"]}), "`ords-dev`", "named already", "service 4 of server 1")
        shutil.rmtree(self.folder / "ords")
        self.folder.joinpath("ords").mkdir()  # and across two systems
        other = self.facts("whse")
        other.update(code="ORDS")
        self.save(other)
        self.write_card("# ORDS\n\n## Who may get in\n\nx\n\n## Traps\n\nx\n\n## Not known\n\nx\n")
        self.found("WHSE: ", "`whse-dev`", "named already by ORDS")

    def test_a_connection_that_is_only_your_own(self) -> None:
        (self.root / ".env").write_text("", encoding="utf-8")
        real = kbsystems.connections.listed(self.root)
        with mock.patch.object(kbsystems.connections, "listed", return_value={**real, "ords-ist": dict(real["ords-ist"], own=True)}):
            self.found("ORDS: ", "`ords-ist`", "only your own", kind="warnings")
            self.assertEqual(self.result()["errors"], [])

    def test_a_template_left(self) -> None:
        self.change(lambda facts: self.server(facts).update(os="<the operating system, without its build>"), "ORDS: ", "system.json", "<the operating system")

    def test_a_less_than_is_no_template(self) -> None:
        facts = self.facts()
        facts["what"] = "keeps orders where age < 5 and count > 2"
        self.save(facts)
        self.assertEqual(self.result()["errors"], [])

    def test_what_a_server_said_of_itself_is_no_template(self) -> None:
        facts = self.facts()  # the last line of @@VERSION on Windows holds `<X64>`
        self.server(facts)["evidence"] = "@@VERSION through ords-dev: Microsoft SQL Server 2019 (X64) on Windows Server 2019 Standard 10.0 <X64> (Build 17763: )"
        self.save(facts)
        self.assertEqual(self.result()["errors"], [])

    def test_the_card(self) -> None:
        good = self.card()
        self.write_card(good.replace("## Traps\n\nNothing known.\n", ""))
        self.found("ORDS: ", "no section `## Traps`")
        self.write_card(good.replace("## Who may get in\n\nDEV", "## Who may get in\n\n## Other\n\nDEV"))
        self.found("`## Who may get in`", "empty")
        self.write_card(good.replace("## Not known\n\nNothing known.", "## Not known\n\n"))
        self.found("`## Not known`", "empty")
        self.write_card(good + "\n<What an agent gets wrong here.>\n")
        self.found("system.md", "<What an agent gets wrong here.>")
        self.write_card(good.replace("# ORDS", "# <CODE>"))
        self.found("system.md", "# <CODE>")
        (self.folder / "ords" / "system.md").unlink()
        self.found("system.md is missing")

    def test_a_long_card(self) -> None:
        self.write_card(self.card() + "x\n" * 60)
        self.found("ORDS: ", "longer than 60", kind="warnings")
        self.assertEqual(self.result()["errors"], [])

    def test_a_path_of_one_computer(self) -> None:
        good = self.card()
        self.write_card(good + "See /Users/somebody/notes.md\n")
        self.found("system.md", "/Users/somebody/")
        self.write_card(good)
        self.change(lambda facts: facts.update(what="see C:\\Users\\somebody"), "system.json", "C:\\Users\\")

    def test_extremes(self) -> None:
        facts = self.facts("whse")
        facts["servers"] = []
        self.save(facts, "whse")
        self.assertEqual(self.result()["errors"], [])
        self.assertIn("No server", kbsystems.ask(self.root, "whse")["next"])
        self.assertIn("; no server is recorded; domains: Orders", kbsystems.ask(self.root)["systems"][1])
        facts["servers"] = [{"env": "dev", "name": f"HOST{number:02}", "level": "verified", "services": [{"kind": "share", "what": "x"}]} for number in range(60)]
        self.save(facts, "whse")
        self.assertEqual(self.result()["errors"], [])
        self.assertEqual(len(kbsystems.ask(self.root, "whse")["servers"]), 120)  # a line per server and one per service

    def test_long_names(self) -> None:
        code, name = "A" * 200, "n" * 200
        (self.folder / code.lower()).mkdir()
        self.save({"schema_version": 1, "code": code, "name": name, "what": "x", "servers": []}, code.lower())
        self.write_card("# x\n\n## Who may get in\n\nx\n\n## Traps\n\nx\n\n## Not known\n\nx\n", code.lower())
        self.assertEqual(self.result()["errors"], [])
        self.assertEqual(kbsystems.ask(self.root, code.lower())["name"], name)

    def test_odd_values_do_not_raise(self) -> None:
        for value in (None, 1, "x", [], {}, [1], [None], {"a": 1}):
            self.save({"schema_version": value, "code": value, "name": value, "what": value, "servers": value, "updated": value})
            self.result()
            kbsystems.ask(self.root)
            self.save({**self.facts("whse"), "code": "ORDS", "servers": [{"env": value, "name": value, "level": value, "os": value, "services": [{"connections": value, "port": value, "what": value}, {"kind": value}]}]})
            self.result()
            kbsystems.ask(self.root, "ORDS")


class Checking(SystemsCase):
    def domain_errors(self, name: str = "Orders", folder: Path = None) -> list:
        return kbstd.check_domain(self.root, folder or self.kb / "domains" / name)["errors"]

    def test_the_sample_passes(self) -> None:
        found = kbstd.check(self.root)
        self.assertEqual((found["errors"], found["warnings"], found["problems"]), (0, 0, []))

    def test_kb_check_reports_the_systems(self) -> None:
        self.write_card("# ORDS\n")
        found = kbstd.check(self.root)
        self.assertEqual([item["domain"] for item in found["problems"]], ["systems"])
        self.assertEqual(found["exit_code"], 1)

    def test_a_system_with_no_folder(self) -> None:
        shutil.rmtree(self.folder / "whse")
        errors = self.domain_errors()
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("`WHSE`", errors[0])
        self.assertIn("generic-kb-system-learn", errors[0])

    def test_a_systems_list_that_cannot_be_read(self) -> None:
        spec = self.kb / "domains" / "Orders" / "domain.yaml"
        whole = spec.read_text(encoding="utf-8")
        head = whole[:whole.index("systems:")]  # the sample writes `systems:` last
        tail = ""
        for block, said in (("systems: NOPE\n", "is not a list"), ("systems:\n  name: NOPE\n", "is not a list"), ("systems:\n  - code: NOPE\n    role: source\n", "Entry 1"),
                            ("systems:\n  - name: ORDS\n  - system: NOPE\n", "Entry 2"), ("systems:\n  - name: 123\n", "Entry 1")):
            spec.write_text(head + block + tail, encoding="utf-8")
            errors = self.domain_errors()
            self.assertEqual(len(errors), 1, (block, errors))
            self.assertIn(said, errors[0], block)
            self.assertIn("- name: <code>", errors[0], block)
        for block in ("systems: []\n", "systems:\n", "systems:\n  - ORDS\n  - name: WHSE\n    role: target\n", ""):
            spec.write_text(head + block + tail, encoding="utf-8")
            self.assertEqual(self.domain_errors(), [], block)

    def test_a_system_registered_beside_the_domain(self) -> None:
        dev = self.root / "DEV"
        shutil.copytree(self.kb / "domains" / "Orders", dev / "domains" / "Orders")
        shutil.move(str(self.folder / "whse"), str(dev / "systems" / "whse"))
        self.assertEqual(self.domain_errors(folder=dev / "domains" / "Orders"), [])
        self.assertTrue(self.domain_errors())

    def test_a_migrated_domain_parks_the_systems_nobody_registered(self) -> None:
        domain = {"systems": [{"name": "ORDS", "role": "processing"}, {"name": "Shop Db", "type": "SQL-Server-database", "role": "target"}, {"name": None}], "open_questions": [{"id": "q-1", "level": "unknown", "note": "n"}]}
        self.assertEqual(kbsystems.parked(self.root, domain, self.kb / "domains" / "Orders"), ["Shop Db"])
        self.assertEqual(domain["systems"], [{"name": "ORDS", "role": "processing"}])  # the entry with no name goes: the check would refuse it
        self.assertEqual([item["id"] for item in domain["open_questions"]], ["q-1", "system-shop-db"])
        self.assertIn("`Shop Db` (SQL-Server-database, target)", domain["open_questions"][1]["note"])
        self.assertIn("generic-kb-system-learn", domain["open_questions"][1]["note"])
        untouched = {"systems": [{"name": "WHSE"}]}
        self.assertEqual(kbsystems.parked(self.root, untouched, self.kb / "domains" / "Orders"), [])
        self.assertEqual(untouched, {"systems": [{"name": "WHSE"}]})

    def test_a_systems_folder_elsewhere(self) -> None:
        copy = self.root / "DEV" / "systems"
        shutil.copytree(self.folder / "whse", copy / "whse")
        found = kbstd.check_path(self.root, copy)
        self.assertEqual((found["domain"], found["objects"], found["exit_code"]), ("systems", 1, 0))
        with self.assertRaises(kbstd.KbError) as raised:
            kbstd.check_path(self.root, copy / "whse")
        self.assertIn(str(copy.resolve()), str(raised.exception))


class ThroughTheCli(SystemsCase):
    def test_kb_system(self) -> None:
        self.assertEqual([line.split()[0] for line in self.cli_json("kb", "system")["systems"]], ["ORDS", "WHSE"])
        self.assertTrue(self.cli_json("kb", "system", "ORDS", "--env", "dev")["servers"][0].startswith("dev ORDSDEV01, "))
        self.assertEqual(self.cli_json("kb", "system", "whse", "--path", str(self.folder))["system"], "WHSE")
        wrong = self.cli("kb", "system", "nope")
        self.assertNotEqual(wrong.returncode, 0)
        self.assertIn("ORDS, WHSE", wrong.stdout + wrong.stderr)

    def test_kb_check(self) -> None:
        self.assertEqual(self.cli_json("kb", "check")["errors"], 0)
        self.assertEqual(self.cli_json("kb", "check", "--path", str(self.folder))["errors"], [])
        self.write_card("# ORDS\n")
        self.assertEqual(self.cli("kb", "check").returncode, 1)


if __name__ == "__main__":
    unittest.main()
