"""1.9.5 (U-f): a model's name is written by one function. `modelLabel` in web/common.js (the board, the task page, the subagents, the rounds, the report) and `modelwords.words` (server texts)
give the same words for the same id; the host's own name wins when it is known. The ids are the ones the host lists and the tests use."""

from __future__ import annotations

import json
import shutil
import subprocess
import unittest
from pathlib import Path

import support  # noqa: F401 - puts the engine on the path

from modules.task import boardserve, modelwords

WEB = Path(__file__).resolve().parents[1] / "engine" / "modules" / "task" / "web"
NODE = shutil.which("node")

IDS = ["claude-sonnet-5-5", "claude-sonnet-5.5", "claude-haiku-5.5", "claude-haiku-4.5", "claude-opus-5.5", "claude-opus-4-1-20250805", "anthropic/claude-sonnet-5.5", "sonnet-5.5",
       "gpt-6-luna", "gpt-5.1-codex", "gpt-5-mini", "o1", "o3-mini", "glm-4-6", "gemini-2.5-pro", "auto", "fusion", "", None]
EXPECT_FULL = ["Claude Sonnet 5.5", "Claude Sonnet 5.5", "Claude Haiku 5.5", "Claude Haiku 4.5", "Claude Opus 5.5", "Claude Opus 4.1", "Claude Sonnet 5.5", "Sonnet 5.5",
               "GPT 6 Luna", "GPT 5.1 Codex", "GPT 5 Mini", "o1", "o3 Mini", "GLM 4.6", "Gemini 2.5 Pro", "Auto", "Fusion", "", ""]


def run_node(ids: list, name: str = "", short: bool = False) -> list:
    script = (WEB / "common.js").read_text(encoding="utf-8")
    start = script.index("function modelLabel(")
    piece = script[start:script.index("const plainWords")]
    code = piece + "\nconsole.log(JSON.stringify(%s.map((id) => modelLabel(id, %s, %s))));" % (json.dumps(ids), json.dumps(name), "true" if short else "false")
    done = subprocess.run([NODE, "-e", code], capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr + done.stdout
    return json.loads(done.stdout)


class PythonWordsTests(unittest.TestCase):
    def test_ids_as_people_read_them(self) -> None:
        self.assertEqual([modelwords.words(item) for item in IDS], EXPECT_FULL)

    def test_short_drops_the_word_claude(self) -> None:
        self.assertEqual(modelwords.words("claude-sonnet-5-5", short=True), "Sonnet 5.5")
        self.assertEqual(modelwords.words("claude-opus-4-1-20250805", "Claude Opus 4.1", True), "Opus 4.1")
        self.assertEqual(modelwords.words("gpt-6-luna", short=True), "GPT 6 Luna")

    def test_the_hosts_name_wins(self) -> None:
        self.assertEqual(modelwords.words("auto", "Copilot Fusion"), "Copilot Fusion")
        self.assertEqual(modelwords.words("gpt-6-luna", "GPT-6 Luna"), "GPT-6 Luna")

    def test_the_page_says_the_hosts_name_and_the_level(self) -> None:
        board = type("B", (), {"link": type("L", (), {"model_list": lambda self: [{"id": "gpt-6-luna", "name": ""}]})()})()
        self.assertEqual(boardserve.Board.model_words(board, {"id": "gpt-6-luna", "config": {"tier": "medium"}}), "GPT 6 Luna · medium")


@unittest.skipUnless(NODE, "node is not installed")
class TwinTests(unittest.TestCase):
    def test_the_page_and_the_server_write_the_same_words(self) -> None:
        self.assertEqual(run_node(IDS), [modelwords.words(item) for item in IDS])
        self.assertEqual(run_node(IDS, short=True), [modelwords.words(item, short=True) for item in IDS])
        self.assertEqual(run_node(IDS[:5], "Host Name"), ["Host Name"] * 5)
        self.assertEqual(run_node(["claude-sonnet-5-5"], "Claude Sonnet 5.5", True), ["Sonnet 5.5"])


if __name__ == "__main__":
    unittest.main()
