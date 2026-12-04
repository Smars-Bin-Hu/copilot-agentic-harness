"""Admin mode: a person switches it on for one session at a terminal; that session may then change guardrail files.

The hook cannot tell which agent is talking, so no agent file gives rights. The session state does; the skill harness-admin says how to work in it.
"""

from __future__ import annotations

import json
import unittest
from typing import Optional

from support import REPO, HarnessTestCase, payload, pre_tool

from core import guardrails, messages
from modules.gate import commands


class _Sink:
    def write(self, _text: str) -> int:
        return 0

    def flush(self) -> None:
        pass


class AdminTestCase(HarnessTestCase):
    session = "admin-1"

    def setUp(self) -> None:
        super().setUp()
        self.base = str(self.root.resolve())
        self.prompt("hello")

    def prompt(self, text: str, session: Optional[str] = None) -> str:
        output = self.hook(payload("UserPromptSubmit", session or self.session, prompt=text))
        return self.context(output)

    def context(self, output: dict) -> str:
        return output.get("additionalContext", "")

    def switch_on(self, session: Optional[str] = None, code: Optional[str] = None) -> dict:
        asked = []

        def reader(question: str) -> str:
            asked.append(question)
            return code if code is not None else question.split("输入 ")[1].split("（")[0]

        return commands.admin_switch_on(self.root, session or self.session, reader=reader, interactive=True, out=_Sink())

    def write(self, relative: str, session: Optional[str] = None, tool: str = "create_file") -> dict:
        data = pre_tool(session or self.session, tool, {"filePath": f"{self.base}/{relative}", "content": "x"})
        data["cwd"] = self.base
        return self.hook(data)

    def term(self, command: str, session: Optional[str] = None) -> dict:
        data = pre_tool(session or self.session, "run_in_terminal", {"command": command, "explanation": "t", "isBackground": False})
        data["cwd"] = self.base
        return self.hook(data)

    def decision(self, output: dict) -> str:
        return output.get("permissionDecision", "")

    def reason(self, output: dict) -> str:
        return output["permissionDecisionReason"]


class SwitchTests(AdminTestCase):
    def test_it_is_for_a_person_at_a_terminal(self) -> None:
        with self.assertRaises(commands.CommandError):
            commands.admin_switch_on(self.root, self.session, reader=lambda _q: "x", interactive=False, out=_Sink())
        completed = self.cli("admin", "on", "--session-id", self.session)
        self.assertEqual(completed.returncode, 1)
        self.assertIn("不由 agent 运行", completed.stderr)
        self.assertNotIn("admin", self.session_state(self.session))

    def test_a_wrong_code_switches_nothing_on(self) -> None:
        with self.assertRaises(commands.CommandError):
            self.switch_on(code="nope")
        self.assertNotIn("admin", self.session_state(self.session))
        self.assertEqual(self.decision(self.write(".harness/policies/gate.json")), "deny")

    def test_an_unknown_session_is_refused(self) -> None:
        with self.assertRaises(commands.CommandError) as caught:
            self.switch_on(session="nobody")
        self.assertIn("没有会话", str(caught.exception))

    def test_on_off_and_status(self) -> None:
        self.assertTrue(self.switch_on()["admin"])
        self.assertEqual([item["session_id"] for item in commands.admin_sessions(self.root)], [self.session])
        self.assertEqual(self.cli_json("admin", "status")["admin_sessions"][0]["session_id"], self.session)
        done = self.cli_json("admin", "off", "--session-id", self.session)
        self.assertEqual((done["admin"], done["was_on"]), (False, True))
        self.assertEqual(commands.admin_sessions(self.root), [])
        self.assertEqual(self.decision(self.write(".harness/policies/gate.json")), "deny")

    def test_an_agent_cannot_run_admin_on(self) -> None:
        for command in (
            f"python3 .harness/engine/cli.py admin on --session-id {self.session}",
            f"python .harness\\engine\\cli.py admin on --session-id {self.session}",
            f"harness admin on --session-id {self.session}",
        ):
            output = self.term(command)
            self.assertEqual(self.decision(output), "deny", command)
            self.assertIn("agent 不运行", self.reason(output))
        self.switch_on()
        self.assertEqual(self.decision(self.term(f"python3 .harness/engine/cli.py admin on --session-id other")), "deny")

    def test_an_agent_may_switch_it_off(self) -> None:
        self.assertEqual(self.decision(self.term(f"python3 .harness/engine/cli.py admin off --session-id {self.session}")), "")

    def test_it_does_not_mix_with_a_task(self) -> None:
        self.cli_json("task", "new", "job", "--kind", "qa", "--session-id", self.session)
        with self.assertRaises(commands.CommandError) as caught:
            self.switch_on()
        self.assertIn("在做任务", str(caught.exception))

    def test_a_subagent_session_cannot_be_admin(self) -> None:
        path = self.state_file(self.session)
        state = json.loads(path.read_text(encoding="utf-8"))
        state["parent_session_id"] = "parent"
        path.write_text(json.dumps(state), encoding="utf-8")
        with self.assertRaises(commands.CommandError) as caught:
            self.switch_on()
        self.assertIn("子 agent", str(caught.exception))


class GateTests(AdminTestCase):
    GUARDRAILS = (
        ".harness/policies/gate.json",
        ".harness/engine/hook.py",
        ".github/hooks/harness.json",
        ".harness/bin/harness",
        ".harness/registry.json",
        ".vscode/settings.json",
    )

    def test_guardrail_files_open_up_for_the_admin_session_only(self) -> None:
        self.prompt("hello", "other")
        for relative in self.GUARDRAILS:
            self.assertEqual(self.decision(self.write(relative)), "deny", relative)
        self.switch_on()
        for relative in self.GUARDRAILS:
            self.assertEqual(self.decision(self.write(relative)), "", relative)
            self.assertEqual(self.decision(self.write(relative, tool="replace_string_in_file")), "", relative)
            self.assertEqual(self.decision(self.write(relative, session="other")), "deny", relative)

    def test_the_runtime_folder_stays_closed(self) -> None:
        self.switch_on()
        for relative in (f".harness/runtime/state/vscode/{self.session}.json", ".harness/runtime/git-approvals.json", ".harness/runtime/logs/hook-errors.jsonl"):
            output = self.write(relative)
            self.assertEqual(self.decision(output), "deny", relative)
            self.assertIn("admin 模式下也不能改", self.reason(output))
        output = self.term("rm .harness/runtime/git-approvals.json")
        self.assertEqual(self.decision(output), "deny")
        self.assertIn("admin 模式下也不能改", self.reason(output))
        self.assertEqual(self.decision(self.term("echo x > .harness/runtime/state/vscode/a.json")), "deny")

    def test_terminal_writes_to_guardrail_files_open_up(self) -> None:
        command = "sed -i '' 's/a/b/' .harness/policies/gate.json"
        self.assertEqual(self.decision(self.term(command)), "deny")
        self.switch_on()
        self.assertEqual(self.decision(self.term(command)), "")
        self.assertEqual(self.decision(self.term("mv .harness/engine/a.py .harness/engine/b.py")), "")

    def test_the_other_rules_stay(self) -> None:
        self.switch_on()
        self.assertEqual(self.decision(self.write(".workspace/reports/r.md")), "deny")
        self.assertEqual(self.decision(self.write(".workspace/sandbox/tasks/t1/.task/task.json")), "deny")
        self.assertEqual(self.decision(self.write(".git/config")), "deny")
        self.assertEqual(self.decision(self.term("rm -rf /")), "deny")
        self.assertEqual(self.decision(self.term("python3 .harness/engine/cli.py approve-command")), "deny")
        for command in ("task approve-promote --task t", "task approve-plan", "task recover", "task review extend --checks 2", "task review set --n 2", "task review waive", "task test runner --env DEV --agent", "task allow --env dev --on", "task allow --conn db1 --on", "task allow --links --on", "task allow --conn db1 --off"):
            self.assertEqual(self.decision(self.term(f"python3 .harness/engine/cli.py {command}")), "deny", command)
        self.assertEqual(self.decision(self.term("curl https://example.com")), "ask")

    def test_a_policy_can_keep_more_closed_but_cannot_open_the_runtime_folder(self) -> None:
        override = self.root / ".harness" / "policies" / "gate.override.json"
        override.write_text(json.dumps({"admin_locked_paths": [".github/hooks/**"]}), encoding="utf-8")
        self.switch_on()
        self.assertEqual(self.decision(self.write(".github/hooks/harness.json")), "deny")
        self.assertEqual(self.decision(self.write(".harness/runtime/git-approvals.json")), "deny")
        self.assertEqual(self.decision(self.write(".harness/policies/gate.json")), "")
        self.assertEqual(guardrails.admin_locked({}), [".harness/runtime/**"])

    def test_the_log_marks_admin_calls(self) -> None:
        self.write("notes.txt")
        self.switch_on()
        self.write("notes.txt")
        rows = [row for row in self.session_log(self.session) if row["event"] == "PreToolUse"]
        self.assertEqual([row.get("admin", False) for row in rows], [False, True])


class RuleTests(AdminTestCase):

    def test_the_rules_say_admin_mode(self) -> None:
        self.assertIn("harness-my-task", self.prompt("hello"))
        self.switch_on()
        text = self.prompt("[review]=1 do it")
        self.assertIn("admin 模式：已开", text)
        self.assertNotIn("harness-my-task", text)
        self.assertIn(self.session, text)
        self.assertIn(".harness/runtime/**", text)
        self.assertIn("admin 模式：已开", self.context(self.hook(payload("SessionStart", self.session))))

    def test_no_subagent(self) -> None:
        self.switch_on()
        for name in ("reviewer", "builder", ""):
            output = self.hook(pre_tool(self.session, "runSubagent", {"agentName": name, "prompt": "p", "description": "d"}))
            self.assertEqual(self.decision(output), "deny", name)
            self.assertIn("admin 模式不允许子 agent", self.reason(output))

    def test_admin_is_never_a_subagent(self) -> None:
        self.prompt("[review]=1 go")
        self.assertEqual(self.decision(self.hook(pre_tool(self.session, "runSubagent", {"agentName": "admin", "prompt": "p", "description": "d"}))), "deny")
        self.cli_json("task", "new", "job", "--kind", "rca", "--session-id", self.session)
        output = self.hook(pre_tool(self.session, "Agent", {"name": "admin", "agent_type": "admin", "prompt": "p"}))
        self.assertEqual(self.decision(output), "deny")
        self.assertIn("只能调用子 agent `reviewer`", self.reason(output))

    def test_no_task(self) -> None:
        self.switch_on()
        completed = self.cli("task", "new", "demo", "--kind", "qa", "--session-id", self.session)
        self.assertEqual(completed.returncode, 1)
        self.assertIn("admin 模式", completed.stderr)
        self.assertFalse((self.root / ".workspace" / "sandbox" / "tasks" / "demo").exists())


class AgentFileTests(unittest.TestCase):
    def test_admin_is_a_mode_with_a_skill_not_an_agent(self) -> None:
        self.assertFalse((REPO / ".github" / "agents" / "admin.agent.md").exists())
        text = (REPO / ".github" / "skills" / "harness-admin" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("name: harness-admin", text.split("---")[1])
        self.assertIn("admin on", text)
        self.assertIn("harness-admin", messages.table("en")["rules.admin"])

    def test_no_agent_file_lists_admin_as_a_subagent(self) -> None:
        for path in (REPO / ".github" / "agents").glob("*.agent.md"):
            head = path.read_text(encoding="utf-8").split("---")[1]
            self.assertNotRegex(head, r"agents:.*admin", path.name)


if __name__ == "__main__":
    unittest.main()
