"""1.7.38 (C12 D1): a held write's card offers to open the connection for the task, and what happens next. The types say how far (`open`); this file follows one call from the gate to the board and back."""

from __future__ import annotations

import json
from typing import Any, Dict
from unittest import mock

from support import pre_tool, use_packs
from taskcase import NAME, SESSION, TASK, TaskCase

from core import approvals, config, outbox
from modules.task import boardserve, taskdesk, tasklife
from modules.task.common import CommandError

DEV = 'sqlcmd -S localhost,14332 -C -Q "UPDATE t SET a = 1 WHERE b = 2"'
IST = 'sqlcmd -S localhost,14331 -C -Q "UPDATE t SET a = 1 WHERE b = 2"'
QAT = 'sqlcmd -S localhost,14330 -C -Q "UPDATE t SET a = 1 WHERE b = 2"'


class OpenFromTheCard(TaskCase):
    def setUp(self) -> None:
        super().setUp()
        use_packs(self.root, "sqlserver", "ado")
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {
            "acmedw-dev": {"type": "sqlserver", "env": "dev", "host": "localhost", "port": "14332", "auth": "sql"},
            "acmedw-ist": {"type": "sqlserver", "env": "ist", "host": "localhost", "port": "14331", "auth": "sql"},
            "acmedw-qat": {"type": "sqlserver", "env": "qat", "host": "localhost", "port": "14330", "auth": "sql"},
            "ado": {"type": "azure-devops", "env": "none", "org": "acme", "project": "demo"}}}), encoding="utf-8")
        self.new()
        self.board = boardserve.Board(self.root, False, 8798, ["task allow", "approve-action", "dismiss action"])

    def term(self, command: str) -> Dict[str, Any]:
        data = pre_tool(SESSION, "run_in_terminal", {"command": command, "explanation": "t", "isBackground": False})
        data["cwd"] = str(self.root)
        return self.hook(data)

    def code(self, system: str) -> str:
        return next(item["code"] for item in reversed(approvals.pending(self.root, 10, file=approvals.ACTIONS)) if item["system"] == system)

    def open(self, name: str, code: str) -> Dict[str, Any]:
        with mock.patch.object(boardserve.Board, "idle", return_value=False):
            return self.board.act("task allow", NAME, "act", code=code, env_name=name, who="on")

    def test_the_card_carries_one_offer_for_the_connection_the_call_reached(self) -> None:
        self.term(DEV)
        card = taskdesk.outbox_view(self.root, TASK)[-1]
        self.assertEqual(card["offers"], [{"system": "acmedw-dev", "env": "dev", "scope": "all", "refs": []}])

    def test_a_connection_a_type_does_not_let_open_gets_no_offer(self) -> None:
        reason = self.term(QAT)["permissionDecisionReason"]
        self.assertEqual(taskdesk.outbox_view(self.root, TASK)[-1]["offers"], [])
        self.assertNotIn(outbox.say("desk.outbox.open", name="acmedw-qat"), reason)

    def test_with_no_task_open_the_card_offers_nothing(self) -> None:
        self.run_cli("task", "close", "--task", TASK, "--force")  # no open task: the call has no task to open a connection for
        self.term(DEV)
        entry = approvals.pending(self.root, 10, file=approvals.ACTIONS)[-1]
        self.assertFalse(entry.get("offers"))

    def test_opening_needs_the_code_of_a_call_that_offers_it(self) -> None:
        self.term(DEV)
        code = self.code("acmedw-dev")
        for name, given in (("acmedw-dev", ""), ("acmedw-dev", "WRONG1"), ("acmedw-ist", code), ("acmedw-qat", code), ("prod", code)):
            with self.assertRaises(CommandError, msg=(name, given)):
                self.open(name, given)
        self.assertEqual(self.data().get("allow_conn", {}), {})

    def test_the_code_of_another_task_opens_nothing_here(self) -> None:
        self.term(DEV)
        code = self.code("acmedw-dev")
        self.prompt("start", session="sess-two")
        self.new(name="job2", session="sess-two")
        with mock.patch.object(boardserve.Board, "idle", return_value=False), self.assertRaises(CommandError):
            self.board.act("task allow", "job2", "act", code=code, env_name="acmedw-dev", who="on")
        self.assertEqual(self.data(f"{tasks_dir()}/job2").get("allow_conn", {}), {})

    def test_opening_does_not_approve_the_call_and_the_page_asks_the_person_to_tell_the_agent(self) -> None:
        self.term(DEV)
        code = self.code("acmedw-dev")
        found = self.open("acmedw-dev", code.lower())
        self.assertEqual((found["on"], found["open"]), (True, ["acmedw-dev"]))
        self.assertEqual(approvals.approved_all(self.root, 10, file=approvals.ACTIONS), [], "an opening is not an approval of the command")
        self.assertEqual(taskdesk.outbox_view(self.root, TASK), [], "the card is no longer a wait")
        said = taskdesk.opened_view(self.root, TASK)
        self.assertEqual([(item["code"], item["names"]) for item in said], [(code, ["acmedw-dev"])])
        view = taskdesk.allow_view(self.root, self.data())
        self.assertEqual([item["name"] for item in view["open"]], ["acmedw-dev"])

    def test_the_pop_names_only_the_connections_a_held_call_of_this_task_offers(self) -> None:
        self.assertEqual(taskdesk.allow_view(self.root, self.data(), TASK)["can"], [], "nothing is held: no names")
        self.assertTrue(taskdesk.allow_view(self.root, self.data(), TASK)["any"], "but a connection could be opened, so the field is drawn")
        self.term(DEV)
        found = taskdesk.allow_view(self.root, self.data(), TASK)
        self.assertEqual(found["can"], ["acmedw-dev"], "not acmedw-ist, which no call of this task reached")

    def test_the_agent_runs_the_command_again_and_it_goes_through_and_the_green_card_goes(self) -> None:
        self.term(DEV)
        self.open("acmedw-dev", self.code("acmedw-dev"))
        self.assertEqual(self.term(DEV), {})
        self.assertEqual(taskdesk.opened_view(self.root, TASK), [])
        self.assertEqual(self.term(IST)["permissionDecision"], "deny", "another connection is still held")

    def test_every_held_call_that_offered_the_connection_is_done_when_it_is_opened_once(self) -> None:
        self.term(DEV)
        self.term('sqlcmd -S localhost,14332 -C -Q "UPDATE t SET b = 2 WHERE a = 1"')
        self.term(IST)
        first = taskdesk.outbox_view(self.root, TASK)[0]["code"]
        self.open("acmedw-dev", first)
        self.assertEqual([item["system"] for item in taskdesk.outbox_view(self.root, TASK)], ["acmedw-ist"])
        self.assertEqual(len(taskdesk.opened_view(self.root, TASK)), 2)

    def test_closing_it_holds_the_next_call_again(self) -> None:
        self.term(DEV)
        self.open("acmedw-dev", self.code("acmedw-dev"))
        with mock.patch.object(boardserve.Board, "idle", return_value=False):
            self.assertEqual(self.board.act("task allow", NAME, "act", env_name="acmedw-dev", who="off")["on"], False)
        self.assertEqual(self.term(DEV)["permissionDecision"], "deny")

    def test_a_line_with_two_connections_has_one_offer_each_and_waits_until_both_are_open(self) -> None:
        line = DEV + " && " + IST
        self.term(line)
        card = taskdesk.outbox_view(self.root, TASK)[-1]
        self.assertEqual(sorted(offer["system"] for offer in card["offers"]), ["acmedw-dev", "acmedw-ist"])
        code = card["code"]
        self.open("acmedw-dev", code)
        card = taskdesk.outbox_view(self.root, TASK)[-1]
        self.assertEqual([offer["system"] for offer in card["offers"]], ["acmedw-ist"], "the card keeps the one that is still held")
        self.assertEqual(taskdesk.opened_view(self.root, TASK), [])
        self.open("acmedw-ist", code)
        self.assertEqual(taskdesk.outbox_view(self.root, TASK), [])
        self.assertEqual([item["names"] for item in taskdesk.opened_view(self.root, TASK)], [["acmedw-dev", "acmedw-ist"]])
        self.assertEqual(self.term(line), {})

    def test_a_line_with_an_openable_and_a_never_openable_connection_offers_no_open_and_says_which_part_waits(self) -> None:
        """1.7.38, F1 M6: opening DEV would still leave the QAT part held, so the card offers nothing (it used to offer DEV, which could never pass the line) and names the part that needs the person."""
        line = DEV + " && " + QAT
        self.term(line)
        card = taskdesk.outbox_view(self.root, TASK)[-1]
        self.assertEqual(card["offers"], [])
        self.assertEqual([(one["system"], one["opens"]) for one in card["holds"]], [("acmedw-dev", True), ("acmedw-qat", False)])
        self.assertEqual(self.term(line)["permissionDecision"], "deny", "the line is held for the person")

    def test_the_linked_items_of_ado_are_opened_from_the_card_by_the_connection_name(self) -> None:
        tasklife.link(self.root, NAME, "ado:123", True)
        tasklife.set_allow(self.root, NAME, "links", False, interactive=True)  # smars-beta opens a linked ticket at once; the person closed them, so a write is held
        self.term("ado comment 123 --text hi")
        card = taskdesk.outbox_view(self.root, TASK)[-1]
        self.assertEqual(card["offers"], [{"system": "ado", "env": "none", "scope": "items", "refs": ["ado:123"]}])
        found = self.open("ado", card["code"])
        self.assertEqual((found["on"], found["env"]), (True, "links"))
        self.assertTrue(self.data()["allow_links"])
        self.assertEqual(self.term("ado comment 123 --text hi"), {})
        self.assertEqual(self.term("ado comment 124 --text hi")["permissionDecision"], "deny", "an item the task does not name is refused")

    def test_the_words_say_linked_items_where_only_they_are_opened(self) -> None:
        from core import messages

        tasklife.link(self.root, NAME, "ado:123", True)
        tasklife.set_allow(self.root, NAME, "links", False, interactive=True)  # smars-beta opens a linked ticket at once; the person closed them, so a write is held
        self.term("ado comment 123 --text hi")
        card = taskdesk.outbox_view(self.root, TASK)[-1]
        self.assertEqual(card["offers"][0]["scope"], "items")  # the page labels this card's button "Open linked items of ado for this task"
        self.open("ado", card["code"])
        shown = taskdesk.opened_view(self.root, TASK)[0]
        self.assertEqual((shown["names"], shown["shown"]), (["ado"], [messages.text("desk.outbox.opened.items", name="ado")]))
        self.term(DEV)
        self.open("acmedw-dev", self.code("acmedw-dev"))
        names = {item["code"]: item for item in taskdesk.opened_view(self.root, TASK)}
        self.assertIn(["acmedw-dev"], [item["shown"] for item in names.values()], "a connection that opens everything keeps its own name")

    def test_the_status_mark_names_what_is_open(self) -> None:
        from modules.task import taskboard

        self.term(DEV)
        self.open("acmedw-dev", self.code("acmedw-dev"))
        tasklife.link(self.root, NAME, "ado:123", True)
        tasklife.set_allow(self.root, NAME, "links", True, interactive=True)
        self.assertEqual(taskboard.opened_marks(self.data()), ["acmedw-dev", taskboard.say("desk.set.open.links")])

    def test_the_next_step_tells_the_agent_what_is_open(self) -> None:
        from modules.task import task as task_ops

        tasklife.set_allow(self.root, NAME, "acmedw-ist", True, interactive=True)
        self.assertIn("acmedw-ist", task_ops.next_step(self.root, TASK, self.data()))


def tasks_dir() -> str:
    from core import tasks

    return tasks.TASKS_DIR
