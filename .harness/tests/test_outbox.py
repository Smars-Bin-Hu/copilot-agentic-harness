"""The outbox (M43-4): a write to an outside system waits for the person, who approves the exact command once (`approve-action`)."""

from __future__ import annotations

import io
from pathlib import Path
import json
import re
import time
import unittest
from unittest import mock
from typing import Any, Dict, List

from support import HarnessTestCase, payload, pre_tool
from taskcase import NAME, SESSION, TASK, TaskCase

from core import messages, outbox
from modules.gate import approvals, commands, wait
from modules.gate.commands import CommandError
from modules.task import taskdesk

# Made-up systems: the harness ships none. A write to `tk` goes to the outbox; `cloudctl ... run` is handed to the person.
SYSTEMS: Dict[str, Any] = {
    "tickets": {"reach": {"cli": "tk"}, "env": "none", "verbs": [{"pattern": r"^(?:show|search)\b", "verb": "read"}], "target": r"^\w+\s+(\S+)"},
    "cloud": {"reach": {"cli": "cloudctl"}, "env": "dev", "verbs": [{"pattern": r"\brun\b", "verb": "exec"}]},
}
COMMENT = 'tk comment T-7 "PR 12 merged"'


ROOT: list = [None]  # the root of the running test: `code_of` reads the entry the handle names (set in OutboxCase.setUp)


def handle_of(reason: str) -> str:
    """The agent's name of the held call, from the gate's text (1.9.2, U12): that is all the agent is told."""
    return re.search(r"\b(W-[0-9A-F]{8})\b", reason).group(1)


def code_of(reason: str) -> str:
    """The code the person types, from the entry the gate's text names by its handle: the text itself does not hold it."""
    handle = handle_of(reason)
    return next(str(item["code"]) for item in approvals._read(ROOT[0], approvals.ACTIONS) if item.get("handle") == handle)


class OutboxCase(TaskCase):
    def setUp(self) -> None:
        super().setUp()
        ROOT[0] = self.root
        (self.root / ".harness" / "policies" / "tools.override.json").write_text(json.dumps({"systems": SYSTEMS}), encoding="utf-8")

    def term(self, command: str, session: str = SESSION) -> Dict[str, Any]:
        data = pre_tool(session, "run_in_terminal", {"command": command, "explanation": "t", "isBackground": False})
        data["cwd"] = str(self.root)
        return self.hook(data)

    def approve(self, code: str) -> Dict[str, Any]:
        return commands.approve_action(self.root, reader=lambda _prompt: code, interactive=True, out=io.StringIO())

    def drafts(self) -> list:
        folder = self.task / "OUTBOX"
        return sorted(folder.glob("*.md")) if folder.is_dir() else []


class OutboxTests(OutboxCase):
    def test_the_agent_is_told_to_have_the_call_approved_on_the_task_page(self) -> None:
        """1.7.23 (H7): the person approves on the task page; the agent no longer tells them to run `harness approve-action` in a terminal."""
        self.new()
        reason = self.term(COMMENT)["permissionDecisionReason"]
        self.assertNotIn("任务页", reason)  # no how-to for the agent: the board shows the card
        self.assertNotIn("在自己的终端运行", reason)
        draft = self.drafts()[0].read_text(encoding="utf-8")
        self.assertNotIn("harness approve-action", draft)
        import json

        for lang in ("en", "zh"):
            found = json.loads((Path(__file__).resolve().parents[1] / "engine" / "core" / f"messages.{lang}.json").read_text(encoding="utf-8"))
            self.assertNotIn("UTC", found["desk.outbox.asked"], lang)
            self.assertNotIn("DROP", found["desk.set.open.tip.pick"], lang)
            self.assertNotIn("approve-action", found["desk.outbox.same_as"], lang)

    def test_a_write_waits_with_a_draft_then_runs_once_after_approval(self) -> None:
        self.new()
        refused = self.term(COMMENT)
        self.assertEqual(refused["permissionDecision"], "deny")
        reason = refused["permissionDecisionReason"]
        code, handle = code_of(reason), handle_of(reason)
        for text in ("approve-action", COMMENT, f"OUTBOX/{handle}-tickets.md"):
            self.assertIn(text, reason)
        self.assertNotIn(code, reason, "1.9.2 (U12): the agent is told the handle; the code the person types is not in what it reads")
        (draft,) = self.drafts()
        self.assertEqual(draft.name, f"{handle}-tickets.md")
        body = draft.read_text(encoding="utf-8")
        self.assertNotIn(code, body + draft.name, "nor in the draft the agent can read")
        self.assertIn(COMMENT, body)
        self.assertIn("等你批准", body)
        self.assertIn("T-7", body)

        self.assertEqual(code_of(self.term(COMMENT)["permissionDecisionReason"]), code)  # asked again: same code, same draft
        self.assertEqual(len(self.drafts()), 1)

        done = self.approve(code)
        self.assertTrue(done["approved"])
        self.assertIn("已于", draft.read_text(encoding="utf-8"))
        context = self.hook(payload("UserPromptSubmit", SESSION, prompt="go on")).get("additionalContext", "")
        self.assertIn(COMMENT, context)  # the agent hears it at its next prompt

        self.assertEqual(self.term(COMMENT), {})  # the same command, once
        self.assertIn("批准并运行", draft.read_text(encoding="utf-8"))
        row = [row for row in self.session_log(SESSION) if row.get("event") == "PreToolUse"][-1]
        self.assertEqual(row["external"]["decision"], "outbox")
        self.assertTrue(row["external"]["approved"])
        self.assertNotIn(COMMENT, self.hook(payload("UserPromptSubmit", SESSION, prompt="next")).get("additionalContext", ""))

        again = self.term(COMMENT)
        self.assertEqual(again["permissionDecision"], "deny")  # used up: a new approval with a new code
        self.assertNotEqual(code_of(again["permissionDecisionReason"]), code)

    def test_the_agent_is_told_to_wait_for_the_code_and_the_gate_lets_that_wait_through(self) -> None:
        """1.7.38 (C12 Q12): a held call tells the agent to run `harness wait --approval <code>`; the wait only reads the approval state, so the gate lets it through, in each spelling of the command."""
        self.new()
        reason = self.term(COMMENT)["permissionDecisionReason"]
        code, handle = code_of(reason), handle_of(reason)
        self.assertNotIn(code, reason)
        self.assertIn(f"wait --approval {handle}", reason)
        self.assertIn("一次等几分钟", reason)  # one lap at a time (wait.lap_seconds); it said 9 minutes before, longer than the cache lives
        self.assertIn("TASK.md", reason)
        for command in (f"harness wait --approval {handle}", f"harness wait --approval {handle} --timeout 540", f"harness.cmd wait --approval {handle}",
                        f".harness/bin/harness wait --approval {handle}", f"python3 .harness/engine/cli.py wait --approval {handle}", f"cd {self.root} && harness wait --approval {handle}"):
            self.assertEqual(self.term(command), {}, command)
        self.assertEqual(self.term("harness approve-action")["permissionDecision"], "deny", "the other command is still the person's alone")

    def test_a_dismissal_keeps_its_reason_for_the_wait_and_the_draft(self) -> None:
        from core import approvals as core_approvals, outbox as core_outbox

        self.new()
        code = code_of(self.term(COMMENT)["permissionDecisionReason"])
        (draft,) = self.drafts()
        done = core_outbox.dismiss_action(self.root, code, interactive=True, reason="other_way", note="  write it\nin the ticket page ")
        self.assertEqual((done["dismissed"], done["reason"], done["note"], done["agent"]), (True, "other_way", "write it in the ticket page", "ended"))
        self.assertIn("换个做法", draft.read_text(encoding="utf-8"))
        self.assertEqual(core_outbox.pending_for(self.root, TASK), [], "no longer held")
        stub = core_approvals.find(self.root, code, 10, file=core_approvals.ACTIONS)
        self.assertEqual((stub["state"], stub["reason"], stub["note"]), ("dismissed", "other_way", "write it in the ticket page"))
        self.assertEqual(core_outbox.decided(stub)["reason"], "other_way")
        self.assertEqual(self.term(COMMENT)["permissionDecision"], "deny", "the same call asked again is a new card")
        self.assertNotEqual(code_of(self.term(COMMENT)["permissionDecisionReason"]), code)

    def test_a_reason_is_one_of_four_and_only_two_take_a_line(self) -> None:
        from core import outbox as core_outbox

        self.new()
        for reason, note, kept in (("command", "x", "x"), ("connection", "x", ""), ("later", "x", ""), ("other_way", "y", "y"), ("", "z", "")):
            code = code_of(self.term(f'tk comment T-7 "{reason or "none"}"')["permissionDecisionReason"])
            done = core_outbox.dismiss_action(self.root, code, interactive=True, reason=reason, note=note)
            self.assertEqual((done["reason"], done["note"]), (reason, kept))
        code = code_of(self.term(COMMENT)["permissionDecisionReason"])
        with self.assertRaises(ValueError):
            core_outbox.dismiss_action(self.root, code, interactive=True, reason="because")
        with self.assertRaises(ValueError):
            core_outbox.dismiss_action(self.root, code, interactive=False, reason="later")
        self.assertEqual(len(core_outbox.pending_for(self.root, TASK)), 1, "a refused dismissal changed nothing")

    def test_a_call_held_before_the_task_gets_its_draft_marked_once_the_task_is_open(self) -> None:
        """1.7.4: the agent tried outside a task, was told to open one, opened it and asked again: the same code, now with a draft; the approval marks that draft."""
        first = self.term(COMMENT)  # no task yet: a code, no draft
        code = code_of(first["permissionDecisionReason"])
        self.new()
        self.assertEqual(code_of(self.term(COMMENT)["permissionDecisionReason"]), code)
        (draft,) = self.drafts()
        self.assertIn(handle_of(first["permissionDecisionReason"]), draft.name)
        self.assertNotIn(code, draft.name)
        self.assertTrue(self.approve(code)["approved"])
        self.assertIn("已于", draft.read_text(encoding="utf-8"))
        self.assertEqual(self.term(COMMENT), {})
        self.assertIn("批准并运行", draft.read_text(encoding="utf-8"))

    def test_a_changed_command_or_another_session_needs_its_own_approval(self) -> None:
        self.new()
        code = code_of(self.term(COMMENT)["permissionDecisionReason"])
        self.approve(code)
        changed = self.term('tk comment T-7 "PR 13 merged"')
        self.assertEqual(changed["permissionDecision"], "deny")
        self.assertNotEqual(code_of(changed["permissionDecisionReason"]), code)
        self.assertEqual(self.term(COMMENT, session="other")["permissionDecision"], "deny")
        self.assertEqual(self.term(COMMENT), {})

    def test_a_wrong_code_or_a_pipe_approves_nothing(self) -> None:
        self.new()
        self.term(COMMENT)
        with self.assertRaises(commands.CommandError):
            self.approve("NOPE00")
        with self.assertRaises(commands.CommandError):
            commands.approve_action(self.root, reader=lambda _p: "x", interactive=False, out=io.StringIO())
        self.assertEqual(self.term(COMMENT)["permissionDecision"], "deny")

    def test_the_agent_cannot_write_a_draft_or_approve_it(self) -> None:
        self.new()
        self.term(COMMENT)
        (draft,) = self.drafts()
        self.assertEqual(self.edit(str(draft))["permissionDecision"], "deny")
        refused = self.term("harness approve-action")
        self.assertEqual(refused["permissionDecision"], "deny")
        self.assertIn("由用户在看板上决定", refused["permissionDecisionReason"])

    def test_under_autorun_it_stops_instead_of_waiting(self) -> None:
        self.new()
        state = self.task / ".task" / "task.json"
        data = json.loads(state.read_text(encoding="utf-8"))
        data["autorun"] = {"state": "on"}
        state.write_text(json.dumps(data), encoding="utf-8")
        for command in (COMMENT, "cloudctl run nightly"):
            refused = self.term(command)
            self.assertEqual(refused["permissionDecision"], "deny")
            self.assertIn("autorun off", refused["permissionDecisionReason"])
        self.assertEqual(approvals.pending(self.root, 10, file=approvals.ACTIONS), [])
        self.assertEqual(self.drafts(), [])

    def test_a_call_the_rules_give_to_a_person_is_a_card_of_the_outbox(self) -> None:
        """1.9.4 (step 4): an exec that the rules give to a person is a held call like a write: a handle, a wait, no `task handoff run`."""
        self.new()
        refused = self.term("cloudctl run nightly")
        reason = refused["permissionDecisionReason"]
        self.assertIn("wait --approval W-", reason)
        self.assertNotIn("handoff", reason)
        (found,) = approvals.pending(self.root, 10, file=approvals.ACTIONS)
        self.assertEqual((found["system"], found["verb"]), ("cloud", "exec"))


class OutboxWithoutTaskTests(HarnessTestCase):
    def test_without_a_task_there_is_a_code_but_no_draft(self) -> None:
        (self.root / ".harness" / "policies" / "tools.override.json").write_text(json.dumps({"systems": SYSTEMS}), encoding="utf-8")
        data = pre_tool("free", "run_in_terminal", {"command": COMMENT, "explanation": "t", "isBackground": False})
        data["cwd"] = str(self.root)
        refused = self.hook(data)
        self.assertEqual(refused["permissionDecision"], "deny")
        self.assertIn("没有打开的任务", refused["permissionDecisionReason"])
        (entry,) = approvals.pending(self.root, 10, file=approvals.ACTIONS)
        self.assertEqual((entry["system"], entry["task"]), ("tickets", ""))


# --- 1.9.2 (U12): the code the person types never reaches the agent ---------------------------------------------------------------------------------------
STATE_FILE = "action-approvals.json"


def mentions(text: str, code: str) -> bool:
    """The code as a word of its own: a hash or an id that merely holds the same six characters is not the code."""
    return re.search(r"(?<![0-9A-Za-z])" + re.escape(code) + r"(?![0-9A-Za-z])", text, re.IGNORECASE) is not None


class HandleTests(OutboxCase):
    def hold(self, command: str = COMMENT) -> Dict[str, str]:
        reason = self.term(command)["permissionDecisionReason"]
        return {"reason": reason, "handle": handle_of(reason), "code": code_of(reason)}

    def entry(self, code: str) -> Dict[str, Any]:
        return approvals.find(self.root, code, 10, file=approvals.ACTIONS) or {}

    def wait(self, name: str, timeout: int = 5) -> Dict[str, Any]:
        now = [0.0]

        def sleep(seconds: float) -> None:
            now[0] += seconds

        return wait.run_approval_wait(self.root, name, timeout, clock=lambda: now[0], sleep=sleep)

    def test_the_handle_is_random_and_apart_from_the_code(self) -> None:
        self.new()
        first, second = self.hold(), self.hold('tk comment T-7 "another"')
        for found in (first, second):
            self.assertRegex(found["handle"], r"^W-[0-9A-F]{8}$")
            self.assertEqual(self.entry(found["code"])["handle"], found["handle"])
            self.assertNotIn(found["code"], found["handle"])
        self.assertNotEqual(first["handle"], second["handle"])
        again = self.hold()  # the same call asked again is the same entry: the same handle and code
        self.assertEqual((again["handle"], again["code"]), (first["handle"], first["code"]))

    def test_no_text_the_agent_can_read_holds_the_code(self) -> None:
        self.new()
        held = self.hold()
        code, handle = held["code"], held["handle"]
        self.assertIn(f"wait --approval {handle}", held["reason"])
        self.assertFalse(mentions(held["reason"], code), "the hook's reason")
        draft = self.drafts()[0]
        self.assertFalse(mentions(draft.read_text(encoding="utf-8") + draft.name, code), "the draft and its name")
        self.assertNotIn("harness approve-action", draft.read_text(encoding="utf-8"), "the draft names no terminal command")
        answers: List[str] = [json.dumps(self.wait(handle, 5), ensure_ascii=False)]  # a lap with no answer, then the last laps
        for _lap in range(3):
            answers.append(json.dumps(self.wait(handle, 5), ensure_ascii=False))
        answers.append(json.dumps(self.wait(handle, 5), ensure_ascii=False))  # used up
        self.assertFalse(any(mentions(text, code) for text in answers), "the answers of the wait")
        for lang in ("en", "zh"):  # and the card's own text no longer says the agent hands the code over
            self.assertNotIn("agent gave you", json.loads((Path(__file__).resolve().parents[1] / "engine" / "core" / f"messages.{lang}.json").read_text(encoding="utf-8"))["desk.outbox.type_code"])
        root = self.root.resolve()
        for path in root.rglob("*"):
            if not path.is_file() or ".git" in path.relative_to(root).parts or path.name == STATE_FILE:
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            self.assertFalse(mentions(text + path.name, code), f"{path.relative_to(root)} holds the code")

    def test_the_answers_after_a_decision_do_not_hold_the_code_either(self) -> None:
        self.new()
        held = self.hold()
        code, handle = held["code"], held["handle"]
        self.assertTrue(self.approve(code)["approved"])
        found = self.wait(handle)
        self.assertEqual((found["approved"], found["state"], found["code"]), (True, "approved", handle))
        self.assertFalse(mentions(json.dumps(found, ensure_ascii=False), code))
        self.assertEqual(self.term(COMMENT), {})  # used once
        used = self.wait(handle)
        self.assertEqual((used["state"], used.get("used")), ("used", True))
        second = self.hold('tk comment T-7 "second"')
        outbox.dismiss_action(self.root, second["code"], interactive=True, reason="command", note="use the dev ticket")
        no = self.wait(second["handle"])
        self.assertEqual((no["dismissed"], no["reason"], no["note"]), (True, "command", "use the dev ticket"))
        self.assertFalse(mentions(json.dumps(no, ensure_ascii=False), second["code"]))

    def test_the_wait_sees_approve_dismiss_open_and_expiry_by_the_handle(self) -> None:
        self.new()
        held = self.hold()
        self.assertEqual((self.wait(held["handle"]).get("waiting"), self.wait(held["handle"]).get("state")), (True, "pending"))
        self.assertEqual(self.entry(held["code"])["wait"]["state"], "lap", "the beat and the lap are marked on the entry the handle names")
        approvals.approve(self.root, held["code"], 10, file=approvals.ACTIONS)
        self.assertEqual(self.wait(held["handle"])["state"], "approved")
        other = self.hold('tk comment T-7 "other"')
        outbox.dismiss_action(self.root, other["code"], interactive=True, reason="later")
        self.assertEqual(self.wait(other["handle"])["state"], "dismissed")
        opened = self.hold('tk comment T-7 "opened"')
        approvals.rewrite(self.root, opened["code"], "s1", 'tk comment T-7 "opened"', 10, extra={"offers": [{"system": "tickets", "env": "none", "scope": "all"}]}, file=approvals.ACTIONS)
        approvals.mark_opened(self.root, opened["code"], ["tickets"], 10, file=approvals.ACTIONS)
        self.assertEqual(self.wait(opened["handle"])["state"], "opened")
        stale = approvals.request(self.root, "vscode", "s9", "tk comment T-9 old", 10, now=time.time() - 25 * 3600, file=approvals.ACTIONS, extra={"system": "tickets", "task": TASK})
        with self.assertRaises(CommandError) as raised:  # a call that ran out of its 24 hours is not there any more
            self.wait(approvals.ref_of(self.root, stale, file=approvals.ACTIONS))
        self.assertIn("W-", str(raised.exception))
        self.assertFalse(mentions(str(raised.exception), stale))

    def test_a_handle_is_not_an_approval_and_the_code_is_no_name_for_the_wait(self) -> None:
        self.new()
        held = self.hold()
        with self.assertRaises(CommandError):
            self.wait(held["code"])  # no way to test a guessed code against the wait
        with self.assertRaises(CommandError):
            self.approve(held["handle"])
        self.assertIsNone(approvals.approve(self.root, held["handle"], 10, file=approvals.ACTIONS))
        self.assertIsNone(approvals.dismiss(self.root, held["handle"], 10, file=approvals.ACTIONS))
        self.assertEqual(self.entry(held["code"])["state"], "pending")
        self.assertEqual(self.term(COMMENT)["permissionDecision"], "deny", "nothing was approved")

    def test_an_entry_written_before_has_no_handle_and_is_waited_on_by_its_code(self) -> None:
        old = approvals.request(self.root, "vscode", "s1", COMMENT, 10, file=approvals.ACTIONS, extra={"system": "tickets", "env": "none", "verb": "write", "task": TASK})
        state = self.root / ".harness" / "runtime" / STATE_FILE
        data = json.loads(state.read_text(encoding="utf-8"))
        for item in data["entries"]:
            item.pop("handle", None)  # how an earlier version wrote it
        state.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(approvals.ref_of(self.root, old, file=approvals.ACTIONS), old)
        self.assertEqual(outbox.draft_of(self.entry(old)), f"{TASK}/OUTBOX/{old}-tickets.md")
        self.assertEqual(self.wait(old.lower())["state"], "pending")
        approvals.approve(self.root, old, 10, file=approvals.ACTIONS)
        self.assertEqual(self.wait(old)["state"], "approved")
        self.assertEqual(approvals.resolve(self.root, "W-00000000", 10, file=approvals.ACTIONS), "")

    def test_the_card_and_the_terminal_still_show_the_code(self) -> None:
        self.new()
        held = self.hold()
        (card,) = [item for item in taskdesk.outbox_view(self.root, TASK)]
        self.assertEqual(card["code"], held["code"], "View shows the code")
        self.assertEqual(card["draft"], f"OUTBOX/{held['handle']}-tickets.md", "the card names the draft by the handle")
        callview = (Path(__file__).resolve().parents[1] / "engine" / "modules" / "task" / "web" / "callview.js").read_text(encoding="utf-8")
        self.assertIn("item.code", callview)
        out = io.StringIO()
        commands.approve_action(self.root, reader=lambda _prompt: held["code"], interactive=True, out=out)
        self.assertIn(held["code"], out.getvalue(), "`approve-action` in the person's own terminal lists the code beside the command")
        self.assertIn(COMMENT, out.getvalue())

    def test_the_agent_cannot_make_the_terminal_print_the_code(self) -> None:
        self.new()
        held = self.hold()
        out = io.StringIO()
        with self.assertRaises(CommandError):
            commands.approve_action(self.root, reader=lambda _prompt: "", interactive=False, out=out)
        self.assertNotIn(held["code"], out.getvalue())

    def test_a_changed_command_takes_over_the_card_and_keeps_both_names(self) -> None:
        """A line of several commands was held whole, then its write alone: the entry keeps its code and its handle, the draft is written again under the handle."""
        self.new()
        whole = self.hold(f'tk show T-7; {COMMENT}')
        short = self.hold(COMMENT)
        self.assertEqual((short["handle"], short["code"]), (whole["handle"], whole["code"]))
        (draft,) = self.drafts()
        self.assertEqual(draft.name, f"{whole['handle']}-tickets.md")
        self.assertFalse(mentions(draft.read_text(encoding="utf-8"), whole["code"]))


class MessageTests(unittest.TestCase):
    def test_the_texts_that_name_a_wait_take_the_handle_and_none_of_them_asks_for_a_code(self) -> None:
        for lang in ("en", "zh"):
            found = json.loads((Path(__file__).resolve().parents[1] / "engine" / "core" / f"messages.{lang}.json").read_text(encoding="utf-8"))
            self.assertNotIn("{code}", found["outbox.draft.how"], lang)
            self.assertIn("{ref}", found["outbox.draft.title"], lang)
            self.assertNotIn("{", found["gate.external.outbox.code"], lang)
            self.assertIn("{code}", found["gate.action.item"], lang)  # the person's terminal lists it
        self.assertIsNotNone(messages)


if __name__ == "__main__":
    unittest.main()


class OutboxOnThePageTests(OutboxCase):
    """1.7.7: a held call is a wait of the task (the board), a card with its facts and the laid-out command (the task page), approved with its code or dismissed from the board."""

    def test_a_held_call_makes_the_task_wait_for_the_person_and_the_page_has_its_card(self) -> None:
        from core import outbox as core_outbox
        from modules.task import taskboard, taskdesk, tasklife

        self.new()
        code = code_of(self.term(COMMENT)["permissionDecisionReason"])
        data = self.data()
        self.assertEqual(tasklife.waiting(self.root, TASK, data)["why"], "outbox")
        held = core_outbox.pending_for(self.root, TASK)
        self.assertEqual([item["code"] for item in held], [code])
        rows, _problems = taskboard.board_rows(self.root, False, 0, ("approve-action",), rewrite=False)
        row = next(item for item in rows["tasks"] if item["task"] == TASK)
        self.assertEqual(row["waiting_why"], "outbox")
        self.assertEqual([item["action"] for item in row["actions"]][0], "approve-action")
        view = taskdesk.outbox_view(self.root, TASK)
        self.assertEqual((view[0]["code"], view[0]["system"], view[0]["verb"], view[0]["command"]), (code, "tickets", "write", COMMENT))
        self.assertEqual(view[0]["layout"]["program"], "tk")
        self.assertTrue(view[0]["draft"].startswith("OUTBOX/"))
        self.assertEqual(view[0]["facts"], {})

    def test_a_held_call_with_line_breaks_keeps_them_on_the_card_and_is_approved_as_written(self) -> None:
        """1.9.2 (F1b): `tk comment T-7 "a` newline `b"` is not `... "a b"`: the card shows the lines as they will run, the approval is for that text, and the one-line spelling is held on its own card."""
        from modules.task import taskdesk

        self.new()
        lines, flat = 'tk comment T-7 "PR 12\nmerged"', 'tk comment T-7 "PR 12 merged"'
        code = code_of(self.term(lines)["permissionDecisionReason"])
        (view,) = taskdesk.outbox_view(self.root, TASK)
        self.assertEqual(view["command"], lines)  # the payload the page draws from: line break kept
        self.assertIn(lines, self.drafts()[0].read_text(encoding="utf-8"))
        self.approve(code)
        other = self.term(flat)
        self.assertEqual(other["permissionDecision"], "deny")  # the one-line spelling is not covered by the approval
        self.assertNotEqual(code_of(other["permissionDecisionReason"]), code)
        self.assertEqual(self.term(lines.replace("\n", "\r\n") + " "), {})  # CRLF and a trailing space: the approved text runs
        self.assertEqual(self.term(lines)["permissionDecision"], "deny")  # once

    def test_a_held_call_the_agent_does_not_wait_for_is_marked_and_is_no_wait_of_the_person(self) -> None:
        """1.7.38 (C11 Q21): "the agent went on" is decided by the wait signal, not by what it ran after the call. Its wait on the code is running, or its wait ran out and it was told to end its turn:
        it waits. It did neither (after the minute or two it has to start the wait): it went on. The card stays (the person may dismiss or approve it), but the task does not say it waits for the person."""
        from core import approvals as core_approvals, outbox as core_outbox
        from modules.task import taskboard, taskdesk, tasklife

        self.new()
        code = code_of(self.term(COMMENT)["permissionDecisionReason"])
        minutes = 10
        self.assertEqual(tasklife.waiting(self.root, TASK, self.data())["why"], "outbox")
        self.assertFalse(taskdesk.outbox_view(self.root, TASK)[0]["moved_on"], "just held: the agent is on its way to start the wait")
        self.assertEqual(taskdesk.outbox_view(self.root, TASK)[0]["agent"], "", "and the card says nothing of the agent yet")
        self.assertEqual(self.term("tk show T-7"), {})  # a read it runs meanwhile: no matter
        self.assertEqual(core_outbox.moved_on(self.root, core_outbox.pending_for(self.root, TASK)), set())
        with mock.patch.object(core_outbox, "START_GRACE_S", 0.0):  # the minutes it has to start a wait cannot be waited for in a test
            self.assertEqual(core_outbox.moved_on(self.root, core_outbox.pending_for(self.root, TASK)), {code}, "no wait was ever started: it went on")
            self.assertNotEqual(tasklife.waiting(self.root, TASK, self.data())["why"], "outbox", "the task is not waiting for the person because of it")
            rows, _problems = taskboard.board_rows(self.root, False, 0, ("approve-action",), rewrite=False)
            row = next(item for item in rows["tasks"] if item["task"] == TASK)
            self.assertNotEqual(row["waiting_why"], "outbox")
            (view,) = taskdesk.outbox_view(self.root, TASK)
            self.assertEqual((view["code"], view["moved_on"], view["agent"]), (code, True, "away"), "still on the page, marked")
            self.assertEqual([item["code"] for item in core_outbox.pending_for(self.root, TASK)], [code], "still held: it can be approved or dismissed")

            core_approvals.wait_mark(self.root, code, "running", minutes, file=core_approvals.ACTIONS)  # its wait is running
            self.assertEqual(core_outbox.moved_on(self.root, core_outbox.pending_for(self.root, TASK)), set())
            self.assertEqual(taskdesk.outbox_view(self.root, TASK)[0]["agent"], "wait")
            self.assertEqual(tasklife.waiting(self.root, TASK, self.data())["why"], "outbox")
            core_approvals.wait_mark(self.root, code, "running", minutes, now=__import__("time").time() - 60, file=core_approvals.ACTIONS)  # the beat is old: its terminal was stopped
            self.assertEqual(core_outbox.moved_on(self.root, core_outbox.pending_for(self.root, TASK)), {code})
            core_approvals.wait_mark(self.root, code, "timeout", minutes, file=core_approvals.ACTIONS)  # its wait ran out: it ended its turn saying what waits
            self.assertEqual(core_outbox.moved_on(self.root, core_outbox.pending_for(self.root, TASK)), set())
            self.assertEqual(taskdesk.outbox_view(self.root, TASK)[0]["agent"], "ended")
            self.assertEqual(tasklife.waiting(self.root, TASK, self.data())["why"], "outbox")
            core_approvals.wait_mark(self.root, code, "gone", minutes, file=core_approvals.ACTIONS)  # stopped for good
            self.assertEqual(core_outbox.moved_on(self.root, core_outbox.pending_for(self.root, TASK)), {code})
            self.approve(code)
            self.assertEqual([item["code"] for item in taskdesk.approved_view(self.root, TASK)], [code])

    def test_what_the_agent_runs_after_a_held_call_does_not_decide_whether_it_waits(self) -> None:
        """The 1.5 s guess of 1.7.38 is gone: a read, a refused call or another held call after the held one change nothing; only the wait signal counts."""
        from core import outbox as core_outbox
        from modules.task import taskdesk

        self.new()
        self.term(COMMENT)
        self.assertEqual(self.term(COMMENT)["permissionDecision"], "deny")  # the same call held again
        self.term('tk comment T-9 "another write"')  # another held call
        self.assertEqual(self.term("tk show T-8"), {})
        self.edit("TASK.md")
        self.assertTrue(all(not item["moved_on"] for item in taskdesk.outbox_view(self.root, TASK)))
        self.assertFalse(hasattr(core_outbox, "MOVED_MARGIN_S"))

    def test_an_approved_call_stays_on_the_page_until_the_command_has_run(self) -> None:
        """1.7.24: the green card is the server's, not the page's memory: it is there after the agent answered or the page was loaded again, and goes when the command ran (the approval is used up)."""
        from modules.task import taskdesk

        self.new()
        code = code_of(self.term(COMMENT)["permissionDecisionReason"])
        self.assertEqual(taskdesk.approved_view(self.root, TASK), [])
        self.approve(code)
        (view,) = taskdesk.approved_view(self.root, TASK)
        self.assertEqual((view["code"], view["command"]), (code, COMMENT))
        self.assertTrue(view["title"], "1.7.25: the card says which call it is (the type's sentence, else the start of the command)")
        self.assertTrue(COMMENT.startswith(view["title"]) or view["title"], view["title"])
        self.assertEqual(taskdesk.outbox_view(self.root, TASK), [], "no longer held")
        self.assertEqual(self.term(COMMENT), {}, "the agent runs it: the approval is used up")
        self.assertEqual(taskdesk.approved_view(self.root, TASK), [])

    def test_a_call_whose_verb_no_rule_names_says_so_on_the_card_and_in_the_draft(self) -> None:
        from modules.task import taskdesk

        self.new()
        systems = {**SYSTEMS, "tickets": {**SYSTEMS["tickets"], "verbs": SYSTEMS["tickets"]["verbs"] + [{"pattern": r"^comment\b", "verb": "write"}]}}
        (self.root / ".harness" / "policies" / "tools.override.json").write_text(json.dumps({"systems": systems}), encoding="utf-8")
        named = self.term(COMMENT)["permissionDecisionReason"]  # `comment` is now a rule of the tickets system: a write it names
        unnamed = self.term('tk "$Q"')["permissionDecisionReason"]  # the verb is in a shell variable the line does not set: nothing names it
        view = {item["command"]: item for item in taskdesk.outbox_view(self.root, TASK)}
        self.assertEqual((view[COMMENT]["named"], view['tk "$Q"']["named"]), (True, False))
        drafts = {path.name: path.read_text(encoding="utf-8") for path in self.drafts()}
        kind_line = lambda text: next(line for line in text.splitlines() if ": write" in line)  # noqa: E731 - the draft is in the user's language
        self.assertIn("(", kind_line(drafts[f"{handle_of(unnamed)}-tickets.md"]))
        self.assertNotIn("(", kind_line(drafts[f"{handle_of(named)}-tickets.md"]))

    def test_a_call_that_goes_through_is_noted_for_the_task_with_what_let_it_through(self) -> None:
        from core import calls

        self.new()
        self.assertEqual(self.term("tk show T-7"), {})  # a read: allowed
        code = code_of(self.term(COMMENT)["permissionDecisionReason"])
        self.approve(code)
        self.assertEqual(self.term(COMMENT), {})  # approved: runs once
        noted = calls.read(self.root, TASK)
        self.assertEqual([(item["how"], item.get("code", ""), item["verb"]) for item in noted], [("allow", "", "read"), ("approved", code, "write")])
        found = calls.leave_of(self.root, TASK, ["tk show T-7", COMMENT, "tk search x"])
        self.assertEqual([(item["how"], item["code"]) for item in found], [("allow", ""), ("approved", code), ("unknown", "")])
        self.assertEqual(calls.summary(found), f"allow,approved:{code},unknown")
        self.assertEqual(calls.parse(f"allow,approved:{code}"), [{"how": "allow", "code": ""}, {"how": "approved", "code": code}])

    def test_a_subagent_reads_but_its_write_is_refused_even_in_an_open_environment(self) -> None:
        from modules.task import tasklife

        self.new()
        tasklife.set_allow(self.root, TASK, "cloud", True, interactive=True)
        def as_reviewer(command: str) -> Dict[str, Any]:
            data = pre_tool(SESSION, "run_in_terminal", {"command": command, "explanation": "t", "isBackground": False})
            data["cwd"], data["agent_type"] = str(self.root), "reviewer"
            return self.hook(data)
        self.assertEqual(as_reviewer("tk show T-7"), {})  # a read (the tickets system names `show`)
        refused = as_reviewer("cloudctl run job-1")
        self.assertIn("reviewer", refused["permissionDecisionReason"])
        self.assertEqual(self.term("cloudctl run job-1"), {})  # the main agent: the connection is open

    def test_the_packs_show_patterns_give_the_facts_of_the_card(self) -> None:
        from modules.task import taskdesk

        systems = json.loads((self.root / ".harness" / "policies" / "tools.override.json").read_text(encoding="utf-8"))["systems"]
        systems["tickets"]["show"] = {"board": r"^tk\s+(\w+)", "id": r"T-(\d+)"}
        (self.root / ".harness" / "policies" / "tools.override.json").write_text(json.dumps({"systems": systems}), encoding="utf-8")
        self.new()
        self.term(COMMENT)
        view = taskdesk.outbox_view(self.root, TASK)
        self.assertEqual(view[0]["facts"], {"board": "comment", "id": "7"})

    def test_the_board_approves_with_the_code_and_dismisses_without_running_anything(self) -> None:
        from modules.task import boardserve, tasklife

        self.new()
        code = code_of(self.term(COMMENT)["permissionDecisionReason"])
        board = boardserve.Board(self.root, False, 8798, ["approve-action", "dismiss action"])
        with mock.patch.object(boardserve.Board, "idle", return_value=False):
            with self.assertRaises(Exception):
                board.act("approve-action", NAME, "act", code="ZZZZZZ")
            done = board.act("approve-action", NAME, "act", code=code)
            self.assertTrue(done["approved"])
            self.assertEqual(self.term(COMMENT), {})  # runs once, as after the terminal
            self.assertEqual(tasklife.waiting(self.root, TASK, self.data())["why"], "")
            held = self.term(COMMENT)["permissionDecisionReason"]
            second, second_handle = code_of(held), handle_of(held)
            gone = board.act("dismiss action", NAME, "act", code=second)
            self.assertTrue(gone["dismissed"])
            self.assertEqual(self.term(COMMENT)["permissionDecision"], "deny")  # not approved: held again, with a new code
            draft = next(path for path in self.drafts() if second_handle in path.name)
            self.assertIn("作废", draft.read_text(encoding="utf-8"))
            self.assertEqual([event["what"] for event in self.data()["events"] if event["what"] == "board"][-2:], ["board", "board"])

    def test_the_page_draws_the_card_and_both_languages_have_its_words(self) -> None:
        from core import messages
        from modules.task import taskhtml

        desk = (taskhtml.WEB / "desk.js").read_text(encoding="utf-8")
        row = (taskhtml.WEB / "callview.js").read_text(encoding="utf-8")  # the row of the card (View, code, Approve, Do not approve) is callview.js's `goRow`, shared with the Super view
        self.assertIn("CALLVIEW.goRow({task: desk.name, item, can,", desk)
        self.assertIn('ACTIONS.call("/api/act", {action: "approve-action", task, step: "act", code: input.value.trim(), seen: {code, files: keep.viewed.get(code) || {}}}, {act: "approve", key: code})', row)  # the code must be typed (hand test B90-b: an empty box approved)
        self.assertIn('const ready = () => can && !working() && keep.viewed.has(code) && input.value.trim().length > 0;', row)
        self.assertNotIn("placeholder: item.code", row)
        self.assertNotIn("placeholder: code", row)  # the box does not show the code
        self.assertIn('ACTIONS.call("/api/act", {action: "dismiss action", task, step: "act", code, reason, note: note || ""}, {act: "dismiss", key: code})', row)  # 1.7.38: with the reason the person chose
        self.assertIn("shade.addEventListener(\"click\"", (taskhtml.WEB / "serve.js").read_text(encoding="utf-8"))  # a click beside the window closes it
        self.assertIn('view.box.classList.add("wide")', desk)
        self.assertIn(".cmd-scroll{max-height:min(50vh,520px);overflow:auto", (taskhtml.WEB / "callview.css").read_text(encoding="utf-8"))  # the window scrolls both ways
        self.assertIn('"outbox", "asking", "accept"]', (taskhtml.WEB / "common.js").read_text(encoding="utf-8"))
        en, zh = messages.table("en"), messages.table("zh")
        for key in ("task.waiting.outbox", "outbox.state.dismissed", "gate.action.dismissed", "desk.outbox.view", "desk.outbox.approve", "desk.outbox.dismiss", "desk.outbox.window", "desk.outbox.view_first"):
            self.assertIn(key, en, key)
            self.assertIn(key, zh, key)



class ExecAsOutboxTests(OutboxCase):
    """1.7.21: an exec a system's rules set to `outbox` is held like a write, with a card the person approves; a system with no environment shows no `(none)` and asks for no `<ENV>`."""

    def setUp(self) -> None:
        super().setUp()
        systems = {"tickets": {**SYSTEMS["tickets"], "verbs": SYSTEMS["tickets"]["verbs"] + [{"pattern": r"^queue\b", "verb": "exec"}], "rules": {"none": {"exec": "outbox"}}}}
        (self.root / ".harness" / "policies" / "tools.override.json").write_text(json.dumps({"systems": systems}), encoding="utf-8")

    def test_the_exec_waits_for_an_approval_and_runs_once(self) -> None:
        self.new()
        held = self.term("tk queue 12")
        self.assertEqual(held["permissionDecision"], "deny")
        reason = held["permissionDecisionReason"]
        self.assertIn("approve-action", reason)
        self.assertNotIn("(none)", reason)
        self.approve(code_of(reason))
        self.assertEqual(self.term("tk queue 12"), {})
        self.assertEqual(self.term("tk queue 12")["permissionDecision"], "deny")

    def test_a_human_exec_of_a_system_with_no_environment_hands_off_without_one(self) -> None:
        systems = {"tickets": {**SYSTEMS["tickets"], "verbs": [{"pattern": r"^queue\b", "verb": "exec"}], "rules": {"none": {"exec": "human"}}}}
        (self.root / ".harness" / "policies" / "tools.override.json").write_text(json.dumps({"systems": systems}), encoding="utf-8")
        self.new()
        reason = self.term("tk queue 12")["permissionDecisionReason"]
        self.assertNotIn("<ENV>", reason)
        self.assertNotIn("(none)", reason)
        self.assertIn("wait --approval W-", reason)
        from core.systems import place

        self.assertEqual((place("cloud", "dev"), place("tickets", "none")), ("cloud (dev)", "tickets"))
