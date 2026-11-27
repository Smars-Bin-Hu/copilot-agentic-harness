"""The agent files of `.github/agents/` as a set, and the `task` agent (the default agent with a short tool list).

Copilot ignores a tool name it does not know and says nothing: a misspelt name in `tools` takes a tool away without an error. So every name is checked here.
"""

from __future__ import annotations

import ast
import json
import re
import unittest
from pathlib import Path
from typing import Any, List

from support import REPO

AGENTS = REPO / ".github" / "agents"
ALIASES = {"read", "search", "edit", "execute", "agent", "web", "todo"}  # the tool sets Copilot knows by name (GitHub docs: Custom agents configuration, Tool aliases)
MCP_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*/(\*|[A-Za-z0-9_.-]+)$")  # `<server>/*` or `<server>/<tool>`: the tools of one MCP server
TASK_TOOLS = ["read", "search", "edit", "execute", "agent"]
BODY_LIMIT = 600  # characters: the body is sent with every model call of the chat


def files() -> List[Path]:
    return sorted(AGENTS.glob("*.agent.md"))


def head(path: Path) -> str:
    return path.read_text(encoding="utf-8").split("---")[1]


def body(path: Path) -> str:
    return path.read_text(encoding="utf-8").split("---", 2)[2]


def field(path: Path, name: str) -> Any:
    """The value of one line of the front matter: a list, a text, or None when the line is not there."""
    for line in head(path).splitlines():
        if line.startswith(name + ":"):
            value = line.split(":", 1)[1].strip()
            if value in ("true", "false"):
                return value == "true"
            try:
                return ast.literal_eval(value)
            except (ValueError, SyntaxError):
                return value
    return None


class EveryAgentFileTests(unittest.TestCase):
    def test_the_name_is_the_file_name(self) -> None:
        self.assertGreaterEqual(len(files()), 5)
        for path in files():
            self.assertEqual(field(path, "name"), path.name[: -len(".agent.md")], path.name)

    def test_every_file_is_registered_indexed_and_in_the_agents_rules(self) -> None:
        registered = json.loads((REPO / ".harness" / "registry.json").read_text(encoding="utf-8"))["modules"]["task"]["files"]
        index = [line for line in (REPO / ".harness" / "INDEX.md").read_text(encoding="utf-8").splitlines() if line.startswith("| `.github/agents/`")]
        rules = (REPO / ".github" / "instructions" / "agents.instructions.md").read_text(encoding="utf-8")
        self.assertEqual(len(index), 1)
        for path in files():
            name = path.name[: -len(".agent.md")]
            self.assertIn(f".github/agents/{path.name}", registered, path.name)
            self.assertIn(f"`{name}`", index[0], path.name)
            self.assertRegex(rules, rf"(?m)^\| {name} \||`{name}` agent", path.name)

    def test_every_tool_name_is_one_copilot_knows(self) -> None:
        for path in files():
            tools = field(path, "tools")
            if tools is None:
                continue  # no list: every tool
            self.assertIsInstance(tools, list, path.name)
            unknown = [name for name in tools if name not in ALIASES and not MCP_NAME.match(str(name))]
            self.assertEqual(unknown, [], path.name)


class TaskAgentTests(unittest.TestCase):
    PATH = AGENTS / "task.agent.md"

    def test_the_tool_list_is_the_short_one(self) -> None:
        self.assertEqual(field(self.PATH, "tools"), TASK_TOOLS)

    def test_it_can_call_the_subagents(self) -> None:
        self.assertIn("agent", field(self.PATH, "tools"))  # the reviewer, the worker and the mapper are called with the `task` tool, which this tool set brings
        self.assertIsNone(field(self.PATH, "agents"))  # `agents: []` is what a subagent has

    def test_the_person_picks_the_model(self) -> None:
        self.assertIsNone(field(self.PATH, "model"))

    def test_it_is_not_in_the_drop_down(self) -> None:
        self.assertIs(field(self.PATH, "user-invocable"), False)

    def test_the_body_stays_short(self) -> None:
        self.assertLess(len(body(self.PATH)), BODY_LIMIT)
        self.assertIn("`AGENTS.md`", body(self.PATH))


if __name__ == "__main__":
    unittest.main()
