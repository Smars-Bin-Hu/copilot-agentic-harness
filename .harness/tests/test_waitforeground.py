"""1.9.4 (D4): a `harness wait` started in the background is refused (it would wake a finished turn when the person answers); the foreground one passes."""

from __future__ import annotations

from support import HarnessTestCase, pre_tool

from modules.gate import harnesscmd


class WaitForegroundTests(HarnessTestCase):
    def ask(self, command: str, **given: str) -> dict:
        data = pre_tool("w", "bash", {"command": command, **given})
        data["cwd"] = str(self.root)
        return self.hook(data)

    def test_the_line_is_read_as_a_wait_in_every_spelling(self) -> None:
        for line in ("harness wait --approval W-AB12CD34", ".harness/bin/harness wait --approval W-AB12CD34", "python3 .harness/engine/cli.py wait --approval W-AB12CD34", "harness --json wait --until x",
                     "bash -c 'harness wait --approval W-AB12CD34'", "pwsh -Command \"harness wait --approval W-AB12CD34\"", "cd x && harness wait --approval W-AB12CD34",
                     "harness w\"\"ait --approval W-AB12CD34", "h''arness wait --approval W-AB12CD34"):  # a quote inside a word: the shell takes it away
            self.assertTrue(harnesscmd.runs_wait(line), line)
        for line in ("harness task list", "sleep 60", "echo wait", "harness job wait j1", "harness task note wait"):
            self.assertFalse(harnesscmd.runs_wait(line), line)

    def test_a_wait_in_the_background_is_refused(self) -> None:
        for command in ("harness wait --approval W-AB12CD34", ".harness/bin/harness wait --approval W-AB12CD34", "pwsh -Command \"harness wait --approval W-AB12CD34\"", "harness w\"\"ait --approval W-AB12CD34"):
            for mode in ("async", "detached", "ASYNC"):
                answer = self.ask(command, mode=mode)
                self.assertEqual(answer.get("permissionDecision"), "deny", (command, mode, answer))
                self.assertRegex(answer.get("permissionDecisionReason", ""), "foreground|前台", answer)  # the test settings may say zh

    def test_a_wait_in_the_foreground_passes_as_before(self) -> None:
        for given in ({}, {"mode": "sync"}, {"mode": "SYNC"}):
            answer = self.ask("harness wait --approval W-AB12CD34", **given)
            self.assertNotIn("wait-background", str(answer), (given, answer))
            self.assertNotIn("后台启动", answer.get("permissionDecisionReason", ""), (given, answer))
            self.assertNotIn("in the background", answer.get("permissionDecisionReason", ""), (given, answer))

    def test_another_background_command_is_not_touched(self) -> None:
        answer = self.ask("sleep 60", mode="async")
        self.assertNotEqual(answer.get("permissionDecision"), "deny", answer)
        answer = self.ask("harness task list", mode="async")
        self.assertNotIn("后台启动", answer.get("permissionDecisionReason", ""), answer)
