"""Event sources (`core/sources.py`): the switch and the numbers, the `sources` of a tool pack, the watch list, one round of looking and what counts as new."""

from __future__ import annotations

import json
import os
import unittest
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest import mock

from support import REPO, HarnessTestCase

from core import connections, sources, toolpacks, watches

LONG = "Load orders " + "n" * 68  # 80 characters
QUOTED = "Bill the customer's {limit} run"
NAMES = ["Load orders nightly", QUOTED, LONG]
QUERY = "SET NOCOUNT ON; SELECT ISNULL((SELECT TOP ({limit}) id, name, at, step, message FROM failed WHERE name IN ({names}) FOR JSON PATH), N'[]') AS runs\n"
KIND = {
    "type": "fakejobs", "label": "Fake jobs", "description": "A made-up job server.", "cli": ["sqlcmd"],
    "fields": {"host": {"label": "Server"}, "port": {"label": "Port", "default": "1433"}, "database": {"label": "Database", "optional": True}},
    "match": "-S\\s+\"?{host},{port}(?![\\w.,-])",
    "auth": {"sql": {"identity": "env", "env": {"FAKE_USER": "account", "FAKE_PASSWORD": "password"}, "args": ""}},
    "test": "sqlcmd -S {host},{port} -Q \"SELECT 1\"",
    "input": {"options": ["-i"]},  # the statements of `-i file` are read and judged
    "verbs": [{"pattern": "\\b(?:insert|update|delete|drop)\\b", "verb": "write"}, {"pattern": "\\bselect\\b", "verb": "read"}],
}
SPEC = {
    "label": "Fake job failed", "type": "fakejobs", "query": "sources/failed.sql",
    "command": "sqlcmd -S {host},{port} {auth} -b -x -y 0 -i \"{file}\"", "limit": 50, "kind": "rca", "playbooks": ["fakejobs-rca"],
}


def make_pack(folder: Path, specs: Optional[Dict[str, Any]] = None, query: str = QUERY) -> Path:
    (folder / "types").mkdir(parents=True, exist_ok=True)
    (folder / "sources").mkdir(exist_ok=True)
    (folder / "skills" / "fakejobs-rca").mkdir(parents=True, exist_ok=True)
    manifest = {"schema_version": 1, "name": "fakejobs", "version": "1.0.0", "harness": "1.9.0", "description": "A made-up job server.",
                "sources": {"failed": SPEC} if specs is None else specs}
    (folder / "toolpack.json").write_text(json.dumps(manifest), encoding="utf-8")
    (folder / "types" / "fakejobs.json").write_text(json.dumps(KIND), encoding="utf-8")
    (folder / "sources" / "failed.sql").write_text(query, encoding="utf-8")
    (folder / "skills" / "fakejobs-rca" / "SKILL.md").write_text("---\nname: fakejobs-rca\ndescription: >\n  Find why a\n  job failed.\n---\n\n# Steps\n", encoding="utf-8")
    return folder


def run(ident: Any, name: str = "Load orders nightly", **extra: Any) -> Dict[str, Any]:
    return dict({"id": ident, "name": name, "at": "2026-12-24T02:50:55", "step": 2, "message": "duplicate key"}, **extra)


class Runner:
    def __init__(self, output: Any = "[]", code: Optional[int] = 0) -> None:
        self.output = output if isinstance(output, str) else json.dumps(output)
        self.code = code
        self.commands: List[str] = []

    def __call__(self, command: str) -> Tuple[Optional[int], str]:
        self.commands.append(command)
        return self.code, self.output


class SourceCase(HarnessTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.company = self.root / "knowledge-base" / "company"
        (self.company / "tools").mkdir(parents=True)
        (self.root / "knowledge-base" / "README.md").write_text("# kb\n", encoding="utf-8")
        self.pack = make_pack(self.company / "tools" / "packs" / "fakejobs")
        self.connect("orders-prod")
        self.sign_in("orders-prod", "reader", "s3cret")
        self.watch([self.entry()])

    def connect(self, alias: str, **fields: Any) -> None:
        path = self.root / ".harness" / "policies" / "connections.override.json"
        found = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {"connections": {}}
        found["connections"][alias] = dict({"type": "fakejobs", "env": "prod", "host": f"{alias}.example.local", "auth": "sql"}, **fields)
        path.write_text(json.dumps(found), encoding="utf-8")

    def sign_in(self, alias: str, account: str, password: str) -> None:
        connections.write_env(self.root, {connections.env_key(alias, "account"): account or None, connections.env_key(alias, "password"): password or None})

    def entry(self, **extra: Any) -> Dict[str, Any]:
        return dict({"source": "fakejobs/failed", "connection": "orders-prod", "names": NAMES}, **extra)

    def watch(self, entries: List[Any]) -> None:
        (self.company / "tools" / "watch.json").write_text(json.dumps({"watch": entries}), encoding="utf-8")

    def row(self) -> Dict[str, Any]:
        return sources.watch_rows(self.root)[0]

    def look(self, output: Any = "[]", code: Optional[int] = 0) -> Tuple[Dict[str, Any], Runner]:
        runner = Runner(output, code)
        return sources.look(self.root, self.row(), runner), runner


class Settings(SourceCase):
    def test_the_shipped_numbers_are_the_fallback(self) -> None:
        shipped = json.loads((REPO / ".harness" / "policies" / "events.json").read_text(encoding="utf-8"))
        self.assertEqual({key: shipped[key] for key in sources.DEFAULTS}, sources.DEFAULTS)
        self.assertEqual(sources.settings(self.root), sources.DEFAULTS)

    def test_the_watch_hours(self) -> None:
        def said(begin: str, end: str, hour: int, minute: int = 0) -> Any:
            found = sources.hours({"from": begin, "to": end}, datetime(2026, 12, 24, hour, minute).timestamp())
            return found.open, found.day, datetime.fromtimestamp(found.change).strftime("%d %H:%M")

        for case, expected in ((("22:00", "08:00", 22), (True, "2026-12-24", "25 08:00")), (("22:00", "08:00", 3), (True, "2026-12-23", "24 08:00")), (("22:00", "08:00", 8), (False, "2026-12-23", "24 22:00")),
                               (("22:00", "08:00", 21, 59), (False, "2026-12-23", "24 22:00")), (("09:00", "17:30", 12), (True, "2026-12-24", "24 17:30")), (("09:00", "17:30", 7), (False, "2026-12-23", "24 09:00")),
                               (("09:00", "17:30", 20), (False, "2026-12-24", "25 09:00")), (("00:00", "00:00", 5), (True, "2026-12-24", "25 00:00")), (("07:00", "07:00", 5), (True, "2026-12-24", "25 00:00"))):
            with self.subTest(case):
                self.assertEqual(said(*case), expected)

    def test_this_computer_changes_them_and_a_bad_value_is_the_shipped_one(self) -> None:
        path = self.root / ".harness" / "policies" / "events.override.json"
        path.write_text(json.dumps({"on": True, "every_seconds": 600, "tasks_per_day": "9", "at_once": True, "run_minutes": 0, "seen_keep": 1}), encoding="utf-8")
        self.assertEqual(sources.settings(self.root), dict(sources.DEFAULTS, on=True, every_seconds=600))
        path.write_text(json.dumps({"every_seconds": 172800, "run_minutes": 2880}), encoding="utf-8")  # no ceiling of our own: two days stay two days
        self.assertEqual(sources.settings(self.root), dict(sources.DEFAULTS, every_seconds=172800, run_minutes=2880))
        path.write_text(json.dumps({"every_seconds": 10 ** 30, "run_minutes": 10 ** 30}), encoding="utf-8")  # more than can be waited
        self.assertEqual(sources.settings(self.root), sources.DEFAULTS)
        path.write_text(json.dumps({"from": "20:00", "to": "8:00"}), encoding="utf-8")  # one bad time: neither counts
        self.assertEqual(sources.settings(self.root), sources.DEFAULTS)
        path.write_text(json.dumps({"on": "yes"}), encoding="utf-8")
        self.assertFalse(sources.settings(self.root)["on"])
        path.write_text("{not json", encoding="utf-8")
        self.assertEqual(sources.settings(self.root), sources.DEFAULTS)


class Declared(SourceCase):
    def test_a_pack_with_sources_is_accepted_and_read(self) -> None:
        self.assertEqual(toolpacks.problems(self.root, self.pack), [])
        found = sources.declared(self.root)
        self.assertEqual(list(found), ["fakejobs/failed"])
        spec = found["fakejobs/failed"]
        self.assertEqual((spec["pack"], spec["playbook_notes"]), ("fakejobs", {"fakejobs-rca": "Find why a job failed."}))
        self.assertTrue(Path(spec["query_path"]).is_file() and Path(spec["query_path"]).is_absolute())

    def test_a_second_source_needs_no_change_of_the_engine(self) -> None:
        make_pack(self.pack, {"failed": SPEC, "stuck": dict(SPEC, label="Fake job stuck", limit=5)})
        self.watch([self.entry(), self.entry(source="fakejobs/stuck")])
        self.assertEqual(sorted(sources.declared(self.root)), ["fakejobs/failed", "fakejobs/stuck"])
        rows = sources.watch_rows(self.root)
        self.assertEqual([sources.ready(self.root, row) for row in rows], [(True, ""), (True, "")])
        found = sources.look(self.root, rows[1], Runner([run(number) for number in range(5)]))
        self.assertEqual((found["ok"], len(found["runs"]), found["full"]), (True, 5, True))

    def test_what_is_wrong_in_a_source_is_reported_and_the_source_is_left_out(self) -> None:
        bad = [{"extra": 1}, {"label": ""}, {"query": "../failed.sql"}, {"query": "sources/none.sql"}, {"command": "sqlcmd -i \"{file}\" | tee x"},
               {"command": "sqlcmd -Q $X"}, {"command": "sqlcmd -Q x"}, {"limit": 201}, {"limit": True}, {"kind": "incident"}, {"playbooks": []}, {"playbooks": ["other-skill"]}]
        for change in bad:
            with self.subTest(change=change):
                make_pack(self.pack, {"failed": dict(SPEC, **change)})
                self.assertEqual(len(toolpacks.problems(self.root, self.pack)), 1)
                self.assertEqual(sources.declared(self.root), {})
        make_pack(self.pack, {"failed": dict(SPEC, extra=1)})
        self.assertIn("extra", toolpacks.problems(self.root, self.pack)[0])
        for specs in ([], {"Bad Key": SPEC}, {"failed": "text"}):
            make_pack(self.pack, specs)
            self.assertEqual(len(toolpacks.problems(self.root, self.pack)), 1, specs)
        make_pack(self.pack, query=QUERY + "-- {database}\n")
        self.assertIn("database", toolpacks.problems(self.root, self.pack)[0])

    def test_a_pack_that_is_off_brings_no_source(self) -> None:
        make_pack(self.root / ".harness" / "toolpacks" / "fakejobs")
        import shutil

        shutil.rmtree(self.pack)
        self.assertEqual(sources.declared(self.root), {})


class WatchList(SourceCase):
    def test_nothing_to_watch_gives_no_row_and_no_query(self) -> None:
        self.watch([])
        self.assertEqual(sources.watch_rows(self.root), [])
        (self.company / "tools" / "watch.json").unlink()
        self.assertEqual(sources.watch_rows(self.root), [])

    def test_a_file_that_cannot_be_read_says_so(self) -> None:
        for text in ("{", "[]", "{\"watch\": 3}"):
            (self.company / "tools" / "watch.json").write_text(text, encoding="utf-8")
            self.assertEqual([(row["ok"], row["why"]) for row in sources.watch_rows(self.root)], [(False, "sources.file_bad")], text)

    def test_a_bad_row_drops_only_itself(self) -> None:
        self.watch(["text", self.entry(names=[]), self.entry(names=["a\nb"]), self.entry(names=["n" * 129]), self.entry(names=["x"] * 51),
                    self.entry(source="no-slash"), self.entry(connection="Bad Name"), self.entry(), self.entry()])
        rows = sources.watch_rows(self.root)
        self.assertEqual([row["why"] for row in rows], ["sources.row.form"] + ["sources.row.names"] * 4 + ["sources.row.form"] * 2 + ["", "sources.row.twice"])
        self.watch(["text", self.entry(names=["a\tb"], connection="orders-dev"), self.entry()])
        rows = sources.watch_rows(self.root)
        self.assertEqual([row["ok"] for row in rows], [False, False, True])
        self.assertEqual((rows[2]["key"], rows[2]["env"], rows[2]["names"]), ("fakejobs/failed|orders-prod", "prod", NAMES))
        self.assertEqual(sources.ready(self.root, rows[1]), (False, "sources.row.names"))

    def test_the_domain_is_used_only_when_the_knowledge_base_has_it(self) -> None:
        (self.root / "knowledge-base" / "domains" / "Orders").mkdir(parents=True)
        self.watch([self.entry(domain="orders"), self.entry(connection="orders-dev", domain="billing")])
        self.assertEqual([row["domain"] for row in sources.watch_rows(self.root)], ["Orders", ""])


class Ready(SourceCase):
    def why(self) -> str:
        return sources.ready(self.root, self.row())[1]

    def test_what_keeps_a_row_from_being_looked_at(self) -> None:
        self.assertEqual(sources.ready(self.root, self.row()), (True, ""))
        self.watch([self.entry(source="fakejobs/none")])
        self.assertEqual(self.why(), "sources.no_source")
        self.watch([self.entry(connection="nobody")])
        self.assertEqual(self.why(), "sources.no_connection")
        self.watch([self.entry()])
        self.connect("orders-prod", type="other")
        self.assertEqual(self.why(), "sources.wrong_type")
        self.connect("orders-prod", host="")
        found, runner = self.look()
        self.assertEqual((found["why"], found["detail"], runner.commands), ("sources.field_missing", "host", []))
        self.connect("orders-prod")
        self.sign_in("orders-prod", "reader", "")
        self.assertEqual(self.why(), "sources.no_password")


class Look(SourceCase):
    def test_the_query_is_filled_and_the_command_runs_it(self) -> None:
        found, runner = self.look()
        self.assertEqual((found["ok"], found["why"], found["runs"]), (True, "", []))
        command = runner.commands[0]
        self.assertTrue(command.startswith("sqlcmd -S orders-prod.example.local,1433 -b -x -y 0 -i \""), command)
        path = Path(command.split('-i "')[1][:-1])
        self.assertEqual(path.parent, (self.root / ".harness" / "runtime" / "sources").resolve())
        query = path.read_text(encoding="utf-8-sig")
        self.assertIn("TOP (50)", query)
        self.assertIn(f"IN (N'Load orders nightly', N'Bill the customer''s {{limit}} run', N'{LONG}')", query)
        self.assertNotIn("s3cret", command + query)
        self.assertTrue(watches.plain_shape(command))

    def test_one_file_for_each_row(self) -> None:
        self.connect("orders-dev", env="dev")
        self.sign_in("orders-dev", "reader", "s3cret")
        self.watch([self.entry(), self.entry(connection="orders-dev", names=["Other"])])
        runner = Runner()
        for row in sources.watch_rows(self.root):
            self.assertTrue(sources.look(self.root, row, runner)["ok"])
        self.assertEqual(len(set(runner.commands)), 2)
        self.assertEqual(len(list((self.root / ".harness" / "runtime" / "sources").glob("*.sql"))), 2)

    def test_a_query_the_gate_does_not_pass_is_not_run(self) -> None:
        make_pack(self.pack, query="DELETE FROM failed WHERE name IN ({names})\n")
        found, runner = self.look()
        self.assertEqual((found["ok"], found["why"], runner.commands), (False, "job.not_read", []))

    def test_the_output_is_one_list_broken_anywhere(self) -> None:
        text = json.dumps([run(12, message="a b " + "x" * 2000), run("9", "load ORDERS nightly", step="no")], ensure_ascii=False)
        found, _ = self.look("\r\n".join(text[at:at + 7] for at in range(0, len(text), 7)) + "\r\n")
        self.assertEqual([(one["id"], one["name"], one["step"]) for one in found["runs"]], [("9", "Load orders nightly", 0), ("12", "Load orders nightly", 2)])
        self.assertEqual((len(found["runs"][1]["message"]), found["runs"][1]["message"][:4], found["dropped"], found["full"]), (1000, "a b ", 0, False))
        self.assertEqual(sorted(found["runs"][0]), sorted(sources.RUN_KEYS))

    def test_half_a_surrogate_pair_and_a_very_long_id_break_nothing(self) -> None:
        found, _ = self.look([run("9" * 5000, message="a\ud800b"), run(10)])
        self.assertEqual([len(one["id"]) for one in found["runs"]], [2, 5000])
        self.assertEqual(found["runs"][1]["message"], "a?b")
        json.dumps(found, ensure_ascii=False).encode("utf-8")

    def test_objects_that_lack_a_key_or_are_not_on_the_list_are_dropped_and_counted(self) -> None:
        listed = [run(1), run(2, "Another job"), {"name": "Load orders nightly", "at": "x"}, run(True), run(3, at=""), {"id": 4, "at": "x"}, "text", run(5, 7)]
        found, _ = self.look(listed)
        self.assertEqual(([one["id"] for one in found["runs"]], found["dropped"]), (["1"], 7))

    def test_output_that_cannot_be_taken_is_a_failed_round(self) -> None:
        for output, why in (("", "sources.empty"), (" \r\n", "sources.empty"), ("Msg 229, denied", "sources.not_json"), ("{}", "sources.not_json"), ("[" * 100000, "sources.not_json"),
                            ("[]" + " " * watches.OUTPUT_CAP, "sources.too_big")):
            with self.subTest(why=why, start=output[:8]):
                found, _ = self.look(output)
                self.assertEqual((found["ok"], found["why"], found["runs"]), (False, why, []))

    def test_an_exit_code_that_is_not_zero_keeps_the_end_of_what_was_said(self) -> None:
        for code in (1, None):
            found, _ = self.look("row x " * 200 + " Login failed for the reader.", code)
            self.assertEqual((found["ok"], found["why"], len(found["detail"])), (False, "sources.exit", 300))
            self.assertTrue(found["detail"].endswith("Login failed for the reader."))

    def test_without_a_saved_identity_the_default_runner_runs_it(self) -> None:
        runner = Runner()
        with mock.patch.object(watches, "identity_runner", return_value=None) as identity, mock.patch.object(watches, "default_runner", return_value=runner):
            self.assertTrue(sources.look(self.root, self.row())["ok"])
        self.assertEqual((identity.call_args[0][2], len(runner.commands)), ("orders-prod", 1))

    def test_with_one_the_identity_runner_runs_it(self) -> None:
        runner = Runner()
        with mock.patch.object(watches, "identity_runner", return_value=runner), mock.patch.object(watches, "default_runner", side_effect=AssertionError):
            self.assertTrue(sources.look(self.root, self.row())["ok"])
        self.assertEqual(len(runner.commands), 1)


class Status(SourceCase):
    """A source of `status`: how each named job did, for a report. It starts nothing."""

    SPEC = {"label": "How fake jobs went", "answers": "status", "type": "fakejobs", "query": "sources/status.sql", "command": SPEC["command"], "limit": 50}

    def setUp(self) -> None:
        super().setUp()
        make_pack(self.pack, {"failed": SPEC, "went": self.SPEC})
        (self.pack / "sources" / "status.sql").write_text("SELECT TOP ({limit}) name FROM jobs WHERE name IN ({names}) AND at > DATEADD(minute, -{minutes}, GETDATE())\n", encoding="utf-8")

    def ask(self, output: Any = "[]", code: Optional[int] = 0, minutes: int = 600) -> Tuple[Dict[str, Any], Runner]:
        runner = Runner(output, code)
        return sources.status(self.root, dict(self.row(), source="fakejobs/went"), minutes, runner), runner

    def test_the_period_is_counted_back_from_the_servers_own_now(self) -> None:
        self.ask(minutes=600)
        (path,) = (self.root / ".harness" / "runtime" / "sources").glob("*.sql")
        self.assertIn("DATEADD(minute, -600, GETDATE())", path.read_text(encoding="utf-8"))

    def test_every_name_has_an_answer_in_the_order_of_the_row(self) -> None:
        found, _runner = self.ask([{"name": NAMES[1], "result": "succeeded", "at": "2026-12-25T02:00:00", "seconds": 61, "runs": 2, "failed": 1, "failed_id": 77, "step": 2, "message": "duplicate key", "enabled": 1},
                                   {"name": NAMES[0].upper(), "result": "failed", "at": None, "seconds": None, "enabled": 0}, {"name": "not listed", "result": "succeeded"}])
        self.assertTrue(found["ok"])
        self.assertEqual([one["name"] for one in found["jobs"]], self.row()["names"])
        said = {one["name"]: one for one in found["jobs"]}
        self.assertEqual((said[NAMES[1]]["result"], said[NAMES[1]]["failed"], said[NAMES[1]]["failed_id"], said[NAMES[1]]["enabled"]), ("succeeded", 1, "77", True))
        self.assertEqual((said[NAMES[0]]["result"], said[NAMES[0]]["at"], said[NAMES[0]]["seconds"], said[NAMES[0]]["enabled"]), ("failed", "", 0, False))
        self.assertEqual({one["result"] for name, one in said.items() if name not in NAMES[:2]} or {"missing"}, {"missing"})

    def test_how_long_when_next_and_whether_it_runs_as_a_rule(self) -> None:
        found, _runner = self.ask([{"name": NAMES[0], "result": "running", "at": "2026-12-25T02:00:00", "seconds": 5, "usual": 600, "ago": 5, "due_in": 0, "expected": 1}, {"name": NAMES[1], "result": "not_run", "usual": None, "ago": "x", "due_in": None, "expected": None}])
        said = {one["name"]: tuple(one[key] for key in ("usual", "ago", "due_in", "expected")) for one in found["jobs"]}
        self.assertEqual((said[NAMES[0]], said[NAMES[1]]), ((600, 5, 0, True), (0, 0, -1, False)))

    def test_what_was_not_seen_is_never_called_good(self) -> None:
        for output, code in (("", 0), ("nonsense", 0), ("[]", 1), ('{"a": 1}', 0)):
            with self.subTest(output=output, code=code):
                found, _runner = self.ask(output, code)
                self.assertFalse(found["ok"])
                self.assertEqual({one["result"] for one in found["jobs"]}, {"unknown"})
        for odd in ("fine", None, 1, ["succeeded"]):
            with self.subTest(odd=odd):
                self.assertEqual(self.ask([{"name": NAMES[0], "result": odd}])[0]["jobs"][0]["result"], "unknown")

    def test_each_kind_of_source_answers_only_its_own_caller(self) -> None:
        self.assertEqual(sources.ready(self.root, dict(self.row(), source="fakejobs/went")), (False, "sources.wrong_answers"))
        self.assertEqual(sources.status(self.root, self.row(), 60, Runner())["why"], "sources.wrong_answers")
        self.assertEqual(sources.look(self.root, dict(self.row(), source="fakejobs/went"), Runner())["why"], "sources.wrong_answers")

    def test_a_source_of_status_may_name_a_task_and_only_it_has_a_period(self) -> None:
        def problems(**change: Any) -> List[str]:
            spec = {key: value for key, value in dict(self.SPEC, **change).items() if value is not None}
            return sources.problems_of(self.pack, {"name": "fakejobs", "sources": {"went": spec}})

        self.assertEqual(problems(), [])
        self.assertEqual(problems(kind="rca", playbooks=["fakejobs-rca"]), [], "the skill of the one task a flow opens for a night")
        self.assertTrue(problems(kind="rca") and problems(playbooks=["fakejobs-rca"]), "both or neither")
        self.assertEqual(len(problems(answers="stories")), 1)
        self.assertTrue(any("minutes" in one for one in problems(answers="events", kind="rca", playbooks=["fakejobs-rca"])))


class Advance(SourceCase):
    def round(self, state: Dict[str, Any], ids: List[int], keep: int = 500, now: float = 100.0) -> List[str]:
        found, _ = self.look([run(number) for number in ids])
        return [one["id"] for one in sources.advance(state, found, keep, now)]

    def test_the_first_look_gives_nothing_and_a_restart_gives_nothing_again(self) -> None:
        state: Dict[str, Any] = {}
        self.assertEqual(self.round(state, [1, 2]), [])
        self.assertEqual((state["baseline_at"], state["looked_at"], state["seen"]), (100.0, 100.0, ["2", "1"]))
        state = json.loads(json.dumps(state))  # what a restart reads back
        self.assertEqual(self.round(state, [1, 2]), [])
        self.assertEqual(self.round(state, [1, 2, 10, 3]), ["3", "10"])
        self.assertEqual(self.round(state, [1, 2, 10, 3]), [])

    def test_a_first_look_with_nothing_is_a_baseline_too(self) -> None:
        state: Dict[str, Any] = {}
        self.assertEqual(self.round(state, []), [])
        self.assertEqual(self.round(state, [1]), ["1"])

    def test_failed_looks_are_counted_and_mark_nothing(self) -> None:
        state: Dict[str, Any] = {}
        failed, _ = self.look("no", 1)
        self.assertEqual(sources.advance(state, failed, 500, 1.0), [])
        self.assertEqual(sources.advance(state, failed, 500, 2.0), [])
        self.assertEqual((state["fails"], state["why"], state["detail"], "baseline_at" in state), (2, "sources.exit", "no", False))
        self.assertEqual(self.round(state, [1]), [])
        self.assertEqual((state["fails"], state["why"], state["detail"]), (0, "", ""))

    def test_the_ids_kept_are_bounded_and_never_forget_what_the_query_still_returns(self) -> None:
        state: Dict[str, Any] = {}
        self.round(state, [1, 2, 3], keep=2)
        self.assertEqual(state["seen"], ["3", "2", "1"])
        self.assertEqual(self.round(state, [3, 4], keep=2), ["4"])
        self.assertEqual(state["seen"], ["4", "3"])


class Edited(SourceCase):
    """The watch list is edited between two rounds: nothing that failed before may come out as new. The query returns the newest `limit` runs of all names together."""

    def setUp(self) -> None:
        super().setUp()
        make_pack(self.pack, {"failed": dict(SPEC, limit=3)})
        self.history = [(number, "quiet") for number in (1, 2, 3)] + [(number, "noisy") for number in (10, 11, 12)]
        self.state: Dict[str, Any] = {}

    def round(self, *names: str) -> List[str]:
        self.watch([self.entry(names=list(names))])
        listed = sorted((one for one in self.history if one[1] in [name.lower() for name in names]), reverse=True)[:3]
        found, _ = self.look([run(number, name) for number, name in listed])
        new = [one["id"] for one in sources.advance(self.state, found, 500, 100.0)]
        self.state = json.loads(json.dumps(self.state))
        return new

    def test_a_name_taken_off_lets_no_old_run_slide_in(self) -> None:
        self.assertEqual(self.round("quiet", "noisy"), [])
        self.assertEqual(self.round("quiet"), [])
        self.history.append((13, "quiet"))
        self.assertEqual(self.round("quiet"), ["13"])

    def test_a_name_added_starts_from_now(self) -> None:
        self.assertEqual(self.round("quiet"), [])
        self.history.append((13, "quiet"))
        self.assertEqual(self.round("quiet", "noisy"), ["13"])  # a listed name's new failure still comes out in the same round
        self.assertEqual(self.round("quiet", "noisy"), [])
        self.history.append((14, "noisy"))
        self.assertEqual(self.round("Quiet", "NOISY"), ["14"])  # another spelling is not another name

    def test_history_purged_on_the_server_lets_no_old_run_slide_in(self) -> None:
        self.assertEqual(self.round("quiet", "noisy"), [])
        self.history = [one for one in self.history if one[1] == "quiet"]
        self.assertEqual(self.round("quiet", "noisy"), [])

    def test_a_larger_limit_lets_no_old_run_slide_in(self) -> None:
        state: Dict[str, Any] = {}
        sources.advance(state, {"ok": True, "full": True, "names": ["a"], "runs": [run("10", "a"), run("11", "a")]}, 500, 1.0)
        later = {"ok": True, "full": False, "names": ["a"], "runs": [run("9", "a"), run("10", "a"), run("11", "a"), run("100", "a")]}
        self.assertEqual([one["id"] for one in sources.advance(state, later, 500, 2.0)], ["100"])

    def test_a_connection_moved_to_another_server_starts_from_now(self) -> None:
        self.assertEqual(self.round("quiet"), [])
        self.connect("orders-prod", host="other.example.local")
        self.history = [(40, "quiet"), (41, "quiet")]
        self.assertEqual(self.round("quiet"), [])
        self.history.append((42, "quiet"))
        self.assertEqual(self.round("quiet"), ["42"])

    def test_a_round_that_was_not_cut_takes_every_unseen_run(self) -> None:
        self.history = [(20, "quiet")]
        self.assertEqual(self.round("quiet"), [])
        self.history.append((5, "quiet"))  # the server counts from the start again
        self.assertEqual(self.round("quiet"), ["5"])


if __name__ == "__main__":
    unittest.main()
