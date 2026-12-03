"""1.9.2 (F1), from the walk test: one command string is judged the same way every time, and what the person approved runs.

The walk test's agent ran `S='sqlcmd ... -Q'` on one line and `$S "select ..."` on the next. The gate held it as a write that needed the person (the `-Q` at the end of the value of `S` was read again as sqlcmd's
`-q` of an environment setting); the person approved it; the card and the agent's text showed the command with its line break turned into a space, the agent sent that, and the gate refused it as a program it
could not read: `S='...' $S "..."` on one line is no assignment before the call (the shell fills in `$S` first, so it is empty). The two strings are two commands; the text now shows the first as it was written, and a
plain SELECT with output-only options is a read whatever way it is written."""

from __future__ import annotations

import unittest

import support  # noqa: F401 - the engine on sys.path

from core import approvals
from test_c13_sql import ShippedCase
from test_gate_lists import SERVER

FLAGS = "-W -s|"
SELECT = '"select count(*) n, count(distinct order_id) d from orders; select i.name from sys.indexes i where object_id=object_id(\'orders\'); select * from load_log;"'


def lines(sql: str = SELECT, flags: str = FLAGS) -> str:
    return f"S='{SERVER} {flags} -Q'\n$S {sql}"  # the assignment on a line of its own, the call on the next


def one_line(sql: str = SELECT, flags: str = FLAGS) -> str:
    return f"S='{SERVER} {flags} -Q' $S {sql}"  # what the shell reads differently: `$S` is empty there


class WalkCase(ShippedCase):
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
