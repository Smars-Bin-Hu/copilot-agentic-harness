"""`harness run <handle>` (1.9.38): the hook puts the approved command in the place of the line, and nothing else gets through by it."""
from __future__ import annotations

import json
import unittest
from typing import Any, Dict

from support import pre_tool
from taskcase import SESSION
from test_git_card import GitCardCase, handle_of

from core import approvals, approvedrun, messages, outbox
from modules.task import chatlive

PUSH = "git push origin feature/late-files"


class RunByHandleTests(GitCardCase):
    def held(self, command: str = PUSH) -> str:
        return handle_of(self.term(command)["permissionDecisionReason"])

    def approved(self, command: str = PUSH) -> str:
        handle = self.held(command)
        self.approve(self.entry()["code"])
        return handle

    def test_the_approved_command_takes_the_place_of_the_line_once(self) -> None:
        handle = self.approved()
        answer = self.term(f"harness run {handle}")
        self.assertEqual(answer, {"modifiedArgs": {"command": PUSH, "explanation": "t", "isBackground": False}}, "the other arguments stay")
        self.assertEqual(approvals.approved_all(self.root, 10, file=approvals.ACTIONS), [], "the approval is used up")
        self.assertNotIn("modifiedArgs", self.term(f"harness run {handle}"), "a second run puts nothing in")
        self.assertEqual(self.entries(), [], "and makes no card")
        self.assertEqual(approvedrun.why_not(self.root, handle)["state"], "used")

    def test_the_command_runs_as_it_was_read_line_breaks_too(self) -> None:
        command = "git add a.sql\ngit commit -m 'one\n  two'"
        self.assertEqual(self.term(f"harness run {self.approved(command)}")["modifiedArgs"]["command"], command)

    def test_before_the_person_decides_or_after_a_no_nothing_is_put_in(self) -> None:
        handle = self.held()
        self.assertNotIn("modifiedArgs", self.term(f"harness run {handle}"))
        self.assertEqual(approvedrun.why_not(self.root, handle)["state"], "pending")
        outbox.dismiss_action(self.root, self.entry()["code"], interactive=True)
        self.assertNotIn("modifiedArgs", self.term(f"harness run {handle}"))
        self.assertEqual(approvedrun.why_not(self.root, handle)["state"], "dismissed")

    def test_another_session_cannot_run_it(self) -> None:
        handle = self.approved()
        self.assertNotIn("modifiedArgs", self.term(f"harness run {handle}", session="another-session-1"))
        self.assertEqual(len(approvals.approved_all(self.root, 10, file=approvals.ACTIONS)), 1, "the approval stays for the session that asked")

    def test_only_the_line_alone_counts(self) -> None:
        handle = self.approved()
        for line in (f"harness run {handle} | head", f"harness run {handle}; git push origin main", f"cd x && harness run {handle}", f"harness run {handle}\nrm -rf .", f"echo harness run {handle}", f"'harness' run {handle}",
                     f"harness run {handle} --force", f"harness run {handle} {handle}", f"X=1 harness run {handle}", f"harness run $(echo {handle})", "harness run W-00000000", "harness run"):
            with self.subTest(line):
                self.assertNotIn("modifiedArgs", self.term(line))
        self.assertEqual(len(approvals.approved_all(self.root, 10, file=approvals.ACTIONS)), 1, "none of them used the approval up")

    def test_the_typed_code_is_no_handle(self) -> None:
        self.held()
        code = self.entry()["code"]
        self.approve(code)
        self.assertEqual(approvedrun.command_for(self.root, SESSION, code), "")
        self.assertEqual(approvedrun.handle_in(f"harness run {code}"), "")

    def test_a_rule_still_judges_the_command_that_is_put_in(self) -> None:
        """An entry whose command the rules never let through (written into the file by hand, or a rule that came later) is refused, and no arguments go back."""
        handle = self.approved()
        file = approvals.path(self.root, approvals.ACTIONS)
        file.write_text(file.read_text(encoding="utf-8").replace(PUSH, "git push --force origin main"), encoding="utf-8")
        answer = self.term(f"harness run {handle}")
        self.assertEqual(answer.get("permissionDecision"), "deny")
        self.assertNotIn("modifiedArgs", answer)

    def test_the_command_typed_again_still_runs(self) -> None:
        self.approved()
        self.assertEqual(self.term(PUSH), {})

    def test_an_edit_or_another_event_is_never_changed(self) -> None:
        handle = self.approved()
        self.assertNotIn("modifiedArgs", self.hook(pre_tool(SESSION, "read_file", {"filePath": str(self.repo_b / "a.sql"), "command": f"harness run {handle}"})))
        data: Dict[str, Any] = pre_tool(SESSION, "run_in_terminal", {"command": f"harness run {handle}"})
        self.assertNotIn("modifiedArgs", self.hook(dict(data, hook_event_name="PostToolUse")))
        self.assertEqual(len(approvals.approved_all(self.root, 10, file=approvals.ACTIONS)), 1)

    def test_the_page_shows_the_command_that_ran_not_the_handle(self) -> None:
        handle = self.approved()
        call = {"toolCallId": "t", "toolName": "bash", "status": "completed", "success": True, "toolInput": json.dumps({"command": f"harness run {handle}", "description": "d"})}
        self.assertIn("run " + handle, chatlive.tool_item(call, "t", False, self.root)["target"], "nothing ran by it yet")
        self.term(f"harness run {handle}")
        for given in (call, dict(call, toolInput=json.loads(call["toolInput"]))):
            item = chatlive.tool_item(given, "t", False, self.root)
            self.assertEqual(((item.get("word") or "") + " " + item["target"]).split()[-3:], PUSH.split()[-3:])
            self.assertEqual(chatlive.detail(given, self.root)["command"], PUSH)
        other = dict(call, toolInput=json.dumps({"command": "harness run W-00000000"}))
        self.assertEqual(approvedrun.shown(self.root, other), other)

    def test_the_words(self) -> None:
        for language in ("en", "zh"):
            table = messages.table(language)
            self.assertIn("`{command} run {handle}`", table["wait.approval.approved"])
            for key in ("pending", "alone", "used", "dismissed", "none"):
                self.assertIn("run.handle." + key, table)
        handle = self.approved()
        entry = approvals.find(self.root, approvals.resolve(self.root, handle, 10, file=approvals.ACTIONS), 10, file=approvals.ACTIONS) or {}
        self.assertIn(f"harness run {handle}", outbox.decided(entry)["next"])
        said = approvedrun.why_not(self.root, handle)["next"]
        self.assertIn(f"harness run {handle}", said)
        self.assertNotIn(PUSH, said, "it never repeats the command")


if __name__ == "__main__":
    unittest.main()
