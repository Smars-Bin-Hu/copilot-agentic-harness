"""1.7.38, C12: a call to a type with lists is judged by its statements: pass list, refuse list, the rest asks. Through the real hook path, with small lists of the test's own (the lists of the sample
type have their own tests in test_gate_sqlserver.py)."""

from __future__ import annotations

import json
import unittest
from typing import Any, Dict
from unittest import mock

import support  # noqa: F401 - the engine on sys.path
from support import REPO, pre_tool, use_packs
from taskcase import NAME, SESSION, TASK, TaskCase

from core import approvals, messages
from modules.gate import external
from modules.task import boardserve

SERVER = "sqlcmd -S localhost,14332 -C -d AcmeDW"
PROD = "sqlcmd -S localhost,14339 -C -d AcmeDW"
LISTS = {
    "reads": [
        r"SELECT\b(?!.*\b(?:INTO|INSERT|UPDATE|DELETE|DROP|EXEC)\b).*",
        r"USE \w+",
        r"SET NOCOUNT (?:ON|OFF)",
    ],
    "writes": [r"UPDATE [\w.]+ SET .+ WHERE .+", r"INSERT INTO [\w.]+ .*"],
    "refuse": [
        {"pattern": r"^(?:!!|:(?:connect|out|setvar)\b)", "reason": {"en": "A sqlcmd line that hides what it does. Run one statement at a time.", "zh": "会藏起动作的 sqlcmd 行。一次只写一条语句。"}},
        {"pattern": r"\$\(", "reason": "A sqlcmd variable is filled in at run time. Write the value in."},
        {"pattern": r"\bexec(?:ute)?\s*\(", "reason": "A string run as SQL. Write the statement itself."},
        {"pattern": r"\bdrop\b", "reason": "A drop is never run here. Ask the user."},
    ],
}


class ListedCase(TaskCase):
    """A task, the sample SQL Server pack with the lists above in place of its own, and a connection in dev and one in prod."""

    def setUp(self) -> None:
        super().setUp()
        use_packs(self.root, "sqlserver")
        path = self.root / ".harness" / "toolpacks" / "sqlserver" / "types" / "sqlserver.json"
        kind = json.loads(path.read_text(encoding="utf-8"))
        kind.update(LISTS)
        kind["verbs"].insert(0, {"pattern": r"(?:^|\s)-q(?:\s|$)", "verb": "write"})  # sqlcmd goes on reading its input after -q
        kind["input"] = {"options": ["-i"], "text": ["-Q"], "include": kind["input"]["include"]}
        path.write_text(json.dumps(kind), encoding="utf-8")
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {
            "acmedw-dev": {"type": "sqlserver", "env": "dev", "host": "localhost", "port": "14332", "auth": "sql"},
            "acmedw-prod": {"type": "sqlserver", "env": "prod", "host": "localhost", "port": "14339", "auth": "sql"}}}), encoding="utf-8")
        self.new()
        self.board = boardserve.Board(self.root, False, 8797, ["task allow", "approve-action", "dismiss action"])

    def script(self, text: str = "select 1;\n", name: str = "x.sql") -> str:
        path = self.root / TASK / "DEV" / "_manual" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        return f"{TASK}/DEV/_manual/{name}"

    def term(self, command: str) -> Dict[str, Any]:
        data = pre_tool(SESSION, "run_in_terminal", {"command": command, "explanation": "t", "isBackground": False})
        data["cwd"] = str(self.root)
        return self.hook(data)

    def pending(self) -> int:
        return len(approvals.pending(self.root, 10, file=approvals.ACTIONS))

    def runs(self, command: str) -> None:
        self.assertEqual(self.term(command), {}, command)

    def held(self, command: str) -> str:
        before = self.pending()
        out = self.term(command)
        self.assertEqual(out.get("permissionDecision"), "deny", command)
        self.assertEqual(self.pending(), before + 1, f"held on a card: {command}")
        return out["permissionDecisionReason"]

    def refused(self, command: str) -> str:
        before = self.pending()
        out = self.term(command)
        self.assertEqual(out.get("permissionDecision"), "deny", command)
        self.assertEqual(self.pending(), before, f"refused, nothing to approve: {command}")
        return out["permissionDecisionReason"]

    def stopped(self, command: str, drop_seen: bool = True) -> str:
        """Not let through: refused, or (1.9.48: the gate is not sure, `handler._unsure`) a card for the person. A line whose DROP the gate reads (`drop_seen`) is refused, never a card."""
        if drop_seen and "DROP TABLE" in command:
            return self.refused(command)
        out = self.term(command)
        self.assertEqual(out.get("permissionDecision"), "deny", command)
        return out["permissionDecisionReason"]

    def open_connection(self) -> None:
        self.held(f'{SERVER} -Q "UPDATE t SET a = 1 WHERE b = 2"')  # a call on the write list: the card offers to open the connection
        code = approvals.pending(self.root, 10, file=approvals.ACTIONS)[-1]["code"]
        with mock.patch.object(boardserve.Board, "idle", return_value=False):
            self.board.act("task allow", NAME, "act", code=code, env_name="acmedw-dev", who="on")

    def classify(self, command: str, language: str = "en"):
        from core import config

        systems = config.load_policy(self.root, "tools")["systems"]
        with mock.patch.dict("os.environ", {"HARNESS_LANGUAGE": language}):
            messages.reset()
            try:
                return external.classify(command, systems, unseen=True, root=self.root, cwd=str(self.root))[0]
            finally:
                messages.reset()


class PassAskRefuseTests(ListedCase):
    def test_a_text_whose_every_statement_is_on_the_read_list_runs(self) -> None:
        self.runs(f'{SERVER} -Q "USE AcmeDW; SET NOCOUNT ON; SELECT TOP 5 * FROM dbo.orders"')
        self.runs(f"{SERVER} -Q 'select a, b from t -- a note\nGO\nselect 2'")

    def test_one_statement_off_the_list_holds_the_call_and_the_card_says_what_it_is(self) -> None:
        reason = self.held(f'{SERVER} -Q "SELECT 1; UPDATE dbo.orders SET a = 1 WHERE id = 3"')
        self.assertIn("「写」", reason)  # the tests run in Chinese: the kind of a call is the word of the board only, 写 (C13 D5), not 写（write）
        action, decision = self.classify(f'{SERVER} -Q "SELECT 1; UPDATE dbo.orders SET a = 1 WHERE id = 3"')
        self.assertEqual((action.zone, action.verb, decision), ("write", "write", "outbox"))
        action, _ = self.classify(f'{SERVER} -Q "SELECT a INTO b FROM c"')
        self.assertEqual((action.zone, action.verb, action.note), ("ask", "write", "SELECT a INTO b FROM c"))

    def test_the_agent_and_the_card_are_told_why_the_call_waits(self) -> None:
        reason = self.held(f'{SERVER} -Q "SELECT a INTO b FROM c"')
        self.assertIn("SELECT a INTO b FROM c", reason)
        self.assertIn(messages.text("gate.external.zone_ask", statement="SELECT a INTO b FROM c", place="acmedw-dev (dev)"), reason)
        entry = approvals.pending(self.root, 10, file=approvals.ACTIONS)[-1]
        self.assertEqual((entry["zone"], entry["zone_note"]), ("ask", "SELECT a INTO b FROM c"))
        self.held(f'{SERVER} -Q "UPDATE dbo.orders SET a = 1 WHERE id = 3"')
        entry = approvals.pending(self.root, 10, file=approvals.ACTIONS)[-1]
        self.assertEqual((entry["zone"], entry.get("zone_note")), ("write", None), "a write the opening would pass says so, with no statement named")

    def test_a_word_after_the_first_words_does_not_make_a_read_of_a_write(self) -> None:
        """Without a semicolon the server reads `SELECT 1 UPDATE ...` as two statements: the pattern of the type must not let the second one hide in the tail."""
        self.held(f'{SERVER} -Q "SELECT 1 UPDATE dbo.orders SET a = 1 WHERE id = 3"')
        self.held(f'{SERVER} -Q "SELECT 1 DELETE FROM dbo.orders"')

    def test_a_statement_the_refuse_list_names_is_refused_with_the_reason_and_nothing_waits(self) -> None:
        reason = self.refused(f'{SERVER} -Q "SELECT 1; DROP TABLE dbo.orders"')
        self.assertIn("A drop is never run here", reason)
        self.assertIn("DROP TABLE dbo.orders", reason)
        reason = self.refused(f'{SERVER} -Q "SELECT 1\n!! rm -rf x"')
        self.assertIn("会藏起动作的 sqlcmd 行", reason)
        for text in ("EXEC('DR' + 'OP TABLE t')", "SELECT '$(SQLCMDPASSWORD)'", "SELECT 1; EXECUTE ('x')"):
            self.refused(f'{SERVER} -Q "{text}"')

    def test_the_refuse_list_sees_the_prepared_text_not_a_string_or_a_comment(self) -> None:
        self.runs(f"{SERVER} -Q \"SELECT 'drop table t' /* drop */ -- drop\"")
        self.refused(f'{SERVER} -Q "DROP /* x */ TABLE t"')

    def test_the_reason_is_in_the_language_of_the_session(self) -> None:
        self.assertIn("A sqlcmd line", self.classify(f'{SERVER} -Q "SELECT 1\n!! x"', "en")[0].reason)
        self.assertIn("会藏起动作", self.classify(f'{SERVER} -Q "SELECT 1\n!! x"', "zh")[0].reason)
        self.assertEqual(self.classify(f'{SERVER} -Q "DROP TABLE t"', "zh")[0].reason, "A drop is never run here. Ask the user.", "a reason written as one string is read in both languages")

    def test_a_text_with_a_shell_variable_is_held_whatever_the_gate_sees_of_it(self) -> None:
        self.held(f'{SERVER} -Q "SELECT 1 $EXTRA"')
        self.assertEqual(self.term(f"{SERVER} -Q \"SELECT 1 `echo x`\"").get("permissionDecision"), "deny")  # a command substitution reads as `$(`: on the refuse list

    def test_a_call_that_gives_the_gate_nothing_to_read_is_held(self) -> None:
        self.held(f'{SERVER} -q "SELECT 1"')  # sqlcmd goes on reading its input after -q
        self.held(f"{SERVER} -E")
        self.held(f"echo 'DROP TABLE t' | {SERVER}")

    def test_an_option_of_the_call_that_is_a_write_holds_it_too(self) -> None:
        self.held(f'{SERVER} -q "SELECT 1" -Q "SELECT 2"')  # -q: the verbs of the type call it a write

    def test_an_empty_text_asks(self) -> None:
        self.held(f'{SERVER} -Q ""')
        self.held(f'{SERVER} -Q "-- nothing"')

    def test_a_text_and_a_file_are_both_judged(self) -> None:
        path = self.script("DROP TABLE t;\n")
        self.refused(f'{SERVER} -Q "SELECT 1" -i {path}')
        read = self.script("SELECT 2;\n", "r.sql")
        self.runs(f'{SERVER} -Q "SELECT 1" -i {read}')

    def test_prod_takes_a_read_only(self) -> None:
        self.runs(f'{PROD} -Q "SELECT 1"')
        self.refused(f'{PROD} -Q "UPDATE dbo.orders SET a = 1 WHERE id = 3"')
        self.refused(f'{PROD} -Q "SELECT a INTO b FROM c"')


class FileTests(ListedCase):
    def test_a_file_of_reads_runs_and_a_statement_off_the_list_holds_it(self) -> None:
        self.runs(f"{SERVER} -i {self.script('USE AcmeDW;' + chr(10) + 'GO' + chr(10) + 'SELECT 1;' + chr(10))}")
        self.held(f"{SERVER} -i {self.script('SELECT 1;' + chr(10) + 'DELETE FROM t;' + chr(10), 'd.sql')}")

    def test_a_refused_statement_in_a_file_refuses_the_call_and_names_the_file(self) -> None:
        path = self.script("SELECT 1;\n!! whoami\n", "s.sql")
        reason = self.refused(f"{SERVER} -i {path}")
        self.assertIn(path, reason)
        self.assertIn("sqlcmd 行", reason)
        action, _ = self.classify(f"{SERVER} -i {path}")
        self.assertEqual((action.zone, action.file, action.file_why), ("refuse", path, "refuse"))

    def test_a_sqlcmd_line_the_lists_do_not_name_asks(self) -> None:
        self.held(f"{SERVER} -i {self.script(':listvar' + chr(10) + 'SELECT 1;' + chr(10), 'o.sql')}")
        self.runs(f"{SERVER} -i {self.script(':on error exit' + chr(10) + 'SELECT 1;' + chr(10), 'o2.sql')}")  # FR 23: this one only changes how sqlcmd reacts to an error

    def test_an_included_file_is_judged_in_its_place_and_a_missing_one_is_told(self) -> None:
        self.script("SELECT 2;\n", "inner.sql")
        self.runs(f"{SERVER} -i {self.script(':r ' + TASK + '/DEV/_manual/inner.sql' + chr(10) + 'SELECT 1;' + chr(10), 'outer.sql')}")
        self.script("!! x\n", "bad.sql")
        self.refused(f"{SERVER} -i {self.script(':r ' + TASK + '/DEV/_manual/bad.sql' + chr(10), 'o2.sql')}")
        reason = self.refused(f"{SERVER} -i {self.script(':r ' + TASK + '/DEV/_manual/gone.sql' + chr(10), 'o3.sql')}")  # 1.9.48: no such file: told at once, no card
        self.assertIn("gone.sql", reason)

    def test_a_file_that_cannot_be_read_asks(self) -> None:
        self.refused(f"{SERVER} -i {TASK}/DEV/_manual/none.sql")  # 1.9.48: no such file: told at once, no card
        path = self.script("select 1;\n")
        self.refused(f"echo 'DROP TABLE t' > {path}; {SERVER} -i {path}")  # 1.7.38 (C13 F2): another command of the line may write the file: refused, two calls
        self.held(f"cat {path}; {SERVER} -i {path}")  # the file named again by a command that only reads: asks, as before

    def test_without_a_root_a_file_is_not_read_and_asks(self) -> None:
        from core import config

        systems = config.load_policy(self.root, "tools")["systems"]
        action = external.classify(f"{SERVER} -i {self.script()}", systems)[0][0]
        self.assertEqual((action.zone, action.file_why), ("ask", "unread"))
        self.assertEqual(external.classify(f'{SERVER} -Q "SELECT 1"', systems)[0][0].zone, "read", "a text needs no root")


class OpenedConnectionTests(ListedCase):
    def test_an_opened_connection_passes_every_call_and_a_closed_one_holds_what_is_off_the_lists(self) -> None:
        for line in ('UPDATE dbo.orders SET status = 1', 'SELECT a INTO b FROM c', 'EXEC dbo.usp_load', 'UPDATE dbo.orders SET a = 1 WHERE id = 3; DELETE FROM dbo.orders'):
            self.held(f'{SERVER} -Q "{line}"')  # 1.8.51: closed, as before
        self.open_connection()
        self.runs(f'{SERVER} -Q "UPDATE dbo.orders SET status = 1 WHERE id = 3"')
        self.runs(f'{SERVER} -Q "USE AcmeDW; INSERT INTO dbo.log SELECT 1"')
        for line in ('UPDATE dbo.orders SET status = 1', 'SELECT a INTO b FROM c', 'EXEC dbo.usp_load', 'UPDATE dbo.orders SET a = 1 WHERE id = 3; DELETE FROM dbo.orders'):
            self.runs(f'{SERVER} -Q "{line}"')  # 1.8.51: opened, every call passes but the refuse list

    def test_an_opened_connection_never_lets_a_refused_statement_through(self) -> None:
        self.open_connection()
        self.refused(f'{SERVER} -Q "UPDATE dbo.orders SET a = 1 WHERE id = 3; DROP TABLE dbo.orders"')
        self.refused(f'{SERVER} -Q "EXEC(\'x\')"')
        self.refused(f"{SERVER} -i {self.script('UPDATE t SET a = 1 WHERE b = 2;' + chr(10) + ':connect prod' + chr(10), 'c.sql')}")

    def test_an_opened_connection_passes_a_script_off_the_lists_but_not_one_it_could_not_read(self) -> None:
        binary = self.script("SELECT 1;\x00\x01", "packed.sql")  # 1.9.48: a missing file is refused at once; a file that is not text is the one the gate cannot read
        self.held(f"{SERVER} -i {binary}")  # closed: held
        self.open_connection()
        self.runs(f"{SERVER} -i {self.script('UPDATE t SET a = 1 WHERE b = 2;' + chr(10), 'w.sql')}")
        self.assertEqual(self.term(f"{SERVER} -i {binary}").get("permissionDecision"), "deny")  # a file the gate cannot read still waits (on the same card): it may hide `!!` (review 2026-11-25)
        self.refused(f"{SERVER} -i {TASK}/DEV/_manual/missing.sql")  # no such file: refused, opened or not
        self.runs(f"{SERVER} -i {self.script(':listvar' + chr(10) + 'UPDATE t SET a = 1 WHERE b = 2;' + chr(10), 'o.sql')}")

    def test_the_card_of_a_held_call_offers_to_open_its_connection(self) -> None:
        self.assertIn("wait --approval", self.held(f'{SERVER} -Q "SELECT a INTO b FROM c"'))  # 1.8.51: opening passes it now
        self.assertIn("wait --approval", self.held(f'{SERVER} -Q "UPDATE dbo.orders SET a = 1 WHERE id = 3"'))


class ProtocolTests(unittest.TestCase):
    def test_the_lists_are_checked_in_the_type_and_in_the_systems(self) -> None:
        from core import connections, systems

        base = {"type": "x", "fields": {"host": {"label": "h"}}, "auth": {"env": {"identity": "env", "env": {}}}, "test": "x -t", "cli": ["x"], "match": "-S {host}", "verbs": [], "input": {"text": ["-Q"]}}
        good = dict(base, reads=["SELECT .*"], writes=["INSERT .*"], refuse=[{"pattern": "drop", "reason": "no"}, {"pattern": "x", "reason": {"en": "a", "zh": "b"}}])
        self.assertEqual(connections.type_problems(good), [])
        for key, value in (("reads", ["("]), ("reads", "SELECT"), ("writes", [""]), ("refuse", [{"pattern": "x"}]), ("refuse", [{"pattern": "(", "reason": "r"}]), ("refuse", [{"pattern": "x", "reason": {"zh": "b"}}]), ("refuse", "drop"), ("input", {"text": []}), ("input", {"text": [1]})):
            self.assertTrue(connections.type_problems(dict(good, **{key: value})), (key, value))
        self.assertTrue(connections.type_problems(dict(base, writes=["INSERT .*"])), "a write list with no read list")
        self.assertTrue(connections.type_problems(dict(base, refuse=[{"pattern": "x", "reason": "r"}])), "a refuse list with no read list")
        system = {"reach": {"cli": ["x"]}, "env": "dev"}
        self.assertEqual(systems.validate({"x": dict(system, reads=["a"], writes=["b"], refuse=[{"pattern": "c", "reason": "d"}], input={"text": ["-Q"]})}), [])
        self.assertTrue(systems.validate({"x": dict(system, refuse=[{"pattern": "c"}])}))

    def test_the_old_unjudged_key_is_accepted_and_does_nothing(self) -> None:
        from core import connections, systems

        self.assertEqual(systems.validate({"x": {"reach": {"cli": ["x"]}, "env": "dev", "input": {"options": ["-i"], "unjudged": "^!!"}}}), [])
        base = {"type": "x", "fields": {"host": {"label": "h"}}, "auth": {"env": {"identity": "env", "env": {}}}, "test": "x -t", "cli": ["x"], "match": "-S {host}", "verbs": []}
        self.assertEqual([item for item in connections.type_problems(dict(base, input={"options": ["-i"], "unjudged": "^!!"})) if "input" in item], [])

# --- 1.9.2 (F1), from the walk test: one command string is judged the same way every time, and what the person approved runs.
# The walk test's agent ran `S='sqlcmd ... -Q'` on one line and `$S "select ..."` on the next. The gate held it as a write that needed the person (the `-Q` at the end of the value of `S` was read again as an environment
# setting, as sqlcmd's `-q`); the person approved it; the card and the agent's text showed the command with its line break turned into a space, the agent sent that, and the gate refused it as a program it could not
# read: `S='...' $S "..."` on one line is no assignment before the call (the shell fills in `$S` first, so it is empty). The two strings are two commands; the text now shows the first as it was written, and a plain
# SELECT with output-only options is a read whatever way it is written.

FLAGS = "-W -s|"
SELECT = '"select count(*) n, count(distinct order_id) d from orders; select i.name from sys.indexes i where object_id=object_id(\'orders\'); select * from load_log;"'


def lines(sql: str = SELECT, flags: str = FLAGS) -> str:
    return f"S='{SERVER} {flags} -Q'\n$S {sql}"  # the assignment on a line of its own, the call on the next


def one_line(sql: str = SELECT, flags: str = FLAGS) -> str:
    return f"S='{SERVER} {flags} -Q' $S {sql}"  # what the shell reads differently: `$S` is empty there


class WalkCase(ListedCase):
    """The task and connections of ListedCase with the type file as it ships (the lists of the sample pack, not the small ones of the cases above)."""

    def setUp(self) -> None:
        super().setUp()
        (self.root / ".harness/toolpacks/sqlserver/types/sqlserver.json").write_text((REPO / ".harness/toolpacks/sqlserver/types/sqlserver.json").read_text(encoding="utf-8"), encoding="utf-8")

    def approve(self, code: str) -> None:
        self.assertIsNotNone(approvals.approve(self.root, code, 10, file=approvals.ACTIONS))

    def last_code(self) -> str:
        return approvals.pending(self.root, 10, file=approvals.ACTIONS)[-1]["code"]


class TheExactCommandOfTheWalkTests(WalkCase):
    def test_a_plain_select_through_a_variable_runs(self) -> None:
        """Before: held as a write on neither list (`-Q` in the value of S was read as `-q`)."""
        self.runs(lines())
        self.assertEqual(self.pending(), 0)

    def test_the_call_the_gate_sees_is_a_read(self) -> None:
        action, decision = self.classify(lines())
        self.assertEqual((action.zone, action.verb, decision), ("read", "read", "allow"))

    def test_the_same_line_written_on_one_line_is_refused_and_says_why(self) -> None:
        reason = self.refused(one_line())
        self.assertIn("`S`", reason)  # the new text names the variable
        self.assertIn("单独写一行", reason)  # the tests run in Chinese: put the assignment on a line of its own

    def test_the_two_forms_are_judged_the_same_way_every_time(self) -> None:
        for _ in range(2):
            self.runs(lines())
            self.refused(one_line())

    def test_a_write_through_a_variable_is_held_approved_and_runs_once_as_written(self) -> None:
        """The case the walk showed from the other side: a held call, the approval, the same text again."""
        sql = '"update dbo.orders set a = 1 where id = 3"'
        reason = self.held(lines(sql))
        self.assertIn(f"-Q'\n$S {sql}", reason)  # the text keeps the line break: the agent sends what it is shown
        self.approve(self.last_code())
        self.assertEqual(self.refused(one_line(sql)).count("`S`") > 0, True)  # the one-line spelling is another command: refused, and it does not use up the approval
        self.runs(lines(sql))  # held, approved: what the person read runs
        self.held(lines(sql))  # once


class OutputOptionsAreReadsTests(WalkCase):
    OPTIONS = ("-W", "-s '|'", "-s','", "-s\"|\"", "-h -1", "-h-1", "-w 200", "-w200", "-y 0", "-Y 20", "-k", "-k1", "-k 2", "-r", "-r1", "-r 0", "-u", "-b", "-e", "-m 1", "-V 11", "-p", "-j", "-R", "-t 30", "-l 5", "-a 4096", "-I", "-N", "-w 80 -W", "-s '|' -W -h -1")

    def test_a_select_with_an_option_that_only_shapes_the_output_is_a_read(self) -> None:
        for option in self.OPTIONS:
            action, decision = self.classify(f'{SERVER} {option} -Q "select 1"')
            self.assertEqual((action.zone, action.verb, decision), ("read", "read", "allow"), option)
            self.runs(f'{SERVER} {option} -Q "select 1"')

    def test_each_option_is_also_a_read_through_a_variable(self) -> None:
        for option in (item for item in self.OPTIONS if "'" not in item and '"' not in item):  # a quote of the option would end the quote of the value
            self.runs(f"S='{SERVER} {option} -Q'\n$S \"select 1\"")

    def test_the_options_that_change_what_runs_or_where_the_output_goes_are_still_held(self) -> None:
        for option in ("-i x.sql", "-o out.txt", "-q 'select 1'", "-c go", "-v a=1 SQLCMDINI=x.sql", "-vSQLCMDINI=x.sql"):
            self.assertNotEqual(self.term(f'{SERVER} {option} -Q "select 1"'), {}, option)

    def test_the_same_options_still_hold_when_the_variable_carries_them(self) -> None:
        for option in ("-q 'select 1'", "-o out.txt", "-v SQLCMDINI=x.sql"):
            self.assertNotEqual(self.term(f"S='{SERVER} {option} -Q'\n$S \"select 1\""), {}, option)

    def test_an_option_that_is_set_in_the_environment_still_holds_the_call(self) -> None:
        """The settings a line made before (`export SQLCMDINI=...;`) are still read as the call's, when the call does not use them."""
        self.assertNotEqual(self.term(f'export SQLCMDINI=x.sql; {SERVER} -Q "select 1"'), {})
        self.assertNotEqual(self.term(f'SQLCMDINI=x.sql\n{SERVER} -Q "select 1"'), {})

    def test_a_statement_that_writes_is_not_made_a_read_by_the_options(self) -> None:
        self.held(f'{SERVER} -W -s "|" -Q "update dbo.orders set a = 1 where id = 3"')
        self.held(lines('"update dbo.orders set a = 1 where id = 3"'))


if __name__ == "__main__":
    unittest.main()
