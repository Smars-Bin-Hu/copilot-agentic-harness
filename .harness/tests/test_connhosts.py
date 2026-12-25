"""One server with a server name and a host name is one connection (`other_hosts`): what the gate, `connections find`, the list check and the form make of the second name."""

from __future__ import annotations

import json
from typing import Any, Dict

from support import HarnessTestCase, use_packs
from test_c13_f2 import DROP, READ, WRITE, SqlCase

from core import connections, connhosts
from modules.task import boardserve


def sql(env: str, host: str, port: str = "1450", **more: Any) -> Dict[str, Any]:
    return {"type": "sqlserver", "env": env, "auth": "windows", "host": host, "port": port, **more}


DEV, SQL01 = "sales-dev-next.example.local", "sql01.example.local"


class GateTests(SqlCase):
    def put(self, listed: Dict[str, Any]) -> None:
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": listed}), encoding="utf-8")

    def reason(self, server: str, statement: str = READ) -> str:
        return str(self.term(f"sqlcmd -S {server} -C {statement}").get("permissionDecisionReason") or "")

    def test_a_call_to_either_name_is_a_call_of_the_connection(self) -> None:
        self.put({"sales-dev": sql("dev", DEV, other_hosts=[SQL01.upper()])})
        for server in (f"{DEV},1450", f"{SQL01},1450", f"SQL01.example.local,1450", f"tcp:{SQL01}:1450"):
            self.runs(f"sqlcmd -S {server} -C {READ}")
            self.assertIn("sales-dev (dev)", self.held(f"sqlcmd -S {server} -C {WRITE}"), server)
            self.refused(f"sqlcmd -S {server} -C {DROP}")

    def test_only_the_whole_name_at_the_port_of_the_connection(self) -> None:
        self.put({"sales-dev": sql("dev", DEV, other_hosts=[SQL01])})
        for server in ("sql01,1450", f"{SQL01},1451", SQL01, f"{SQL01}.evil,1450", f"x{SQL01},1450", "sql01xexample.local,1450", "10.0.0.1,1450"):
            self.refused_how(f"sqlcmd -S {server} -C {READ}")

    def test_a_prod_server_is_prod_by_both_names(self) -> None:
        self.put({"sales-prod": sql("prod", "sales-prod.example.local", other_hosts="sql09.example.local")})
        self.runs(f"sqlcmd -S sql09.example.local,1450 -C {READ}")
        self.assertIn("sales-prod (prod)", self.reason("sql09.example.local,1450", WRITE))

    def test_written_once_it_counts_for_every_database_of_the_server(self) -> None:
        self.put({"sales-dev": sql("dev", DEV, database="sales", other_hosts=[SQL01]), "stage-dev": sql("dev", DEV, database="stage")})
        self.assertEqual(connhosts.others(connections.listed(self.root), connections.types(self.root)), {"sales-dev": [SQL01], "stage-dev": [SQL01]})

    def test_the_host_of_a_connection_stays_that_connections(self) -> None:
        self.put({"sales-dev": sql("dev", DEV, other_hosts=[SQL01]), "raw-dev": sql("dev", SQL01)})
        self.assertEqual(connections.faults(self.root), [])
        self.assertIn("raw-dev (dev)", self.held(f"sqlcmd -S {SQL01},1450 -C {WRITE}"))

    def test_a_name_of_another_environment_or_of_two_servers_is_a_fault_and_nothing_runs(self) -> None:
        for listed, word in (({"sales-dev": sql("dev", DEV, other_hosts=[SQL01]), "sales-prod": sql("prod", SQL01)}, "sales-prod"),
                             ({"sales-dev": sql("dev", DEV, other_hosts=[SQL01]), "sales-prod": sql("prod", "sales-prod.example.local", other_hosts=[SQL01])}, DEV),
                             ({"sales-dev": sql("dev", DEV, other_hosts=[SQL01]), "hr-dev": sql("dev", "hr.example.local", other_hosts=[SQL01])}, DEV)):
            self.put(listed)
            self.assertIn(word, " ".join(one["problem"] for one in connections.faults(self.root)))
            for server in (SQL01, DEV):
                self.assertIn(SQL01, self.reason(f"{server},1450"))
            self.assertEqual(connhosts.others(connections.listed(self.root), connections.types(self.root)), {})

    def test_a_connection_of_ones_own_never_takes_a_name_from_the_company(self) -> None:
        self.put({"sales-prod": sql("prod", SQL01)})
        connections.write_env(self.root, {connections.env_key("mine", key): value for key, value in {"alias": "mine", **sql("dev", DEV, other_hosts=SQL01)}.items()})
        self.assertIn("sales-prod (prod)", self.reason(f"{SQL01},1450", WRITE))
        self.runs(f"sqlcmd -S {DEV},1450 -C {READ}")


class NameTests(HarnessTestCase):
    def setUp(self) -> None:
        super().setUp()
        use_packs(self.root, "sqlserver", "ado")
        self.kinds = connections.types(self.root)

    def test_an_address_is_read_as_people_write_it(self) -> None:
        for text, found in (("sql01,1450", ("sql01", "1450")), ("tcp:sql01:1450", ("sql01", "1450")), (" sql01.a.b. ", ("sql01.a.b", "")), ("sql01 , 01450", ("sql01", "1450")), ("srv\\inst", ("srv\\inst", ""))):
            self.assertEqual(connhosts.bare(text), found)

    def test_the_port_may_be_written_when_it_is_the_connections(self) -> None:
        for value in ([f"{SQL01},1450"], f"{SQL01},1450", f"{SQL01}:1450"):
            listed = {"a": sql("dev", DEV, other_hosts=value)}
            self.assertEqual((connhosts.others(listed, self.kinds), connhosts.problems(listed, self.kinds)), ({"a": [SQL01]}, []), value)
        listed = {"a": sql("dev", DEV, port="", other_hosts=f"{SQL01},1433, sql02")}  # the default port of the type
        self.assertEqual(connhosts.others(listed, self.kinds), {"a": [SQL01, "sql02"]})

    def test_what_is_no_name_is_said_and_never_used(self) -> None:
        for value in ([f"{SQL01},1500"], ["sql 01"], [".*"], ["a|b"], [{"x": 1}], ["$env:HOST"]):
            listed = {"a": sql("dev", DEV, other_hosts=value)}
            self.assertEqual((connhosts.others(listed, self.kinds), len(connhosts.problems(listed, self.kinds))), ({}, 1), value)

    def test_a_type_without_a_host_has_no_other_hosts(self) -> None:
        listed = {"ado": {"type": "azure-devops", "env": "none", "org": "acme", "other_hosts": ["x"]}}
        self.assertEqual((connhosts.others(listed, self.kinds), connhosts.problems(listed, self.kinds)), ({}, []))

    def test_a_list_without_the_field_is_as_before(self) -> None:
        listed = {"a": sql("dev", DEV), "b": sql("prod", SQL01)}
        self.assertEqual((connhosts.others(listed, self.kinds), connhosts.problems(listed, self.kinds)), ({}, []))


class FindTests(NameTests):
    def setUp(self) -> None:
        super().setUp()
        listed = {"sales-dev": sql("dev", DEV, database="sales", other_hosts=[SQL01]), "stage-dev": sql("dev", DEV, database="stage"),
                  "sales-ist": sql("ist", "sales-ist-dev.example.local", other_hosts=["sql02.example.local"]), "hr-dev": sql("dev", "hr.example.local")}
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": listed}), encoding="utf-8")

    def names(self, words: str) -> list:
        return [one["alias"] for one in connections.find(self.root, words)["matches"]]

    def test_every_address_leads_to_the_connections_of_the_server_and_no_other(self) -> None:
        for words in (DEV, f"{DEV},1450", SQL01, "SQL01.example.local,1450", "sql01", "sales-dev-next", f"sqlcmd {SQL01}"):
            self.assertEqual(self.names(words), ["sales-dev", "stage-dev"], words)
        self.assertEqual(self.names("sql02"), ["sales-ist"])

    def test_a_dev_inside_an_address_asks_for_no_environment(self) -> None:
        self.assertEqual(self.names("sales-ist-dev.example.local"), ["sales-ist"])

    def test_the_other_words_still_count(self) -> None:
        self.assertEqual(self.names(f"{SQL01} stage"), ["stage-dev", "sales-dev"])
        self.assertEqual(self.names(f"{SQL01} ist"), [])
        self.assertEqual(self.names(f"{SQL01},1500"), [])
        self.assertEqual(self.names("sales-dev"), ["sales-dev", "stage-dev", "hr-dev"])  # the name of a connection stays a name

    def test_the_answer_names_the_other_address(self) -> None:
        done = self.cli("connections", "find", SQL01)
        self.assertIn(SQL01, done.stdout)
        self.assertIn(f"sqlcmd -S {DEV},1450", done.stdout)


class FormTests(HarnessTestCase):
    def setUp(self) -> None:
        super().setUp()
        use_packs(self.root, "sqlserver")
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {"sales-prod": sql("prod", SQL01)}}), encoding="utf-8")
        self.board = boardserve.Board(self.root, False, 8797, [])

    def test_a_name_the_company_has_in_another_environment_is_refused_before_the_test(self) -> None:
        with self.assertRaises(ValueError) as caught:
            self.board.servers({"step": "test", "alias": "mine", "own": sql("dev", DEV, other_hosts=SQL01), "account": "D\\u", "password": "x"})
        self.assertIn("sales-prod", str(caught.exception))

    def test_a_kept_connection_gives_its_other_addresses_to_the_page_and_to_the_export(self) -> None:
        own = {key: str(value) for key, value in sql("dev", DEV, other_hosts="sql05, sql06").items()}
        connections.save(self.root, "mine", {"account": "D\\u", "password": "x"}, own)
        row = next(one for one in self.board.servers({"step": "list"})["connections"] if one["alias"] == "mine")
        self.assertEqual(row["other_hosts"], "sql05, sql06")
        self.assertEqual(connections.export(self.root)["connections"]["mine"]["other_hosts"], "sql05, sql06")
        connections.edit(self.root, "mine", dict(own, other_hosts=""), {})
        self.assertNotIn("other_hosts", connections.listed(self.root)["mine"])
