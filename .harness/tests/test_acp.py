"""`core/acp.py` (1.10): the stdio JSON-RPC client of `copilot --acp`, against a stand-in process (`data/fake_acp_agent.py`)."""

from __future__ import annotations

import json
import os
import queue
import sys
import tempfile
import threading
import unittest
from unittest import mock
from pathlib import Path
from typing import Any, Dict, List

import support  # noqa: F401 - HARNESS_COPILOT_CLI=off: nothing here touches the real Copilot CLI

from core import acp

FAKE = Path(__file__).resolve().parent / "data" / "fake_acp_agent.py"


def fake(script: Dict[str, Any], folder: str) -> acp.Agent:
    path = os.path.join(folder, "script.json")
    with open(path, "w") as handle:
        json.dump(script, handle)
    env = dict(os.environ, FAKE_ACP_SCRIPT=path, FAKE_ACP_LOG=os.path.join(folder, "log.jsonl"))
    got: "queue.Queue[Dict[str, Any]]" = queue.Queue()
    agent = acp.Agent([sys.executable, str(FAKE)], folder, env, got.put)
    agent.got = got  # type: ignore[attr-defined]
    agent.start()
    return agent


class FindTests(unittest.TestCase):
    def test_off_switches_it_off_and_a_given_path_wins(self) -> None:
        self.assertIsNone(acp.find_copilot({"HARNESS_COPILOT_CLI": "off", "PATH": "/usr/bin"}))
        self.assertEqual(acp.find_copilot({"HARNESS_COPILOT_CLI": "/x/copilot"}, exists=lambda p: p == "/x/copilot"), "/x/copilot")
        self.assertIsNone(acp.find_copilot({"HARNESS_COPILOT_CLI": "/x/copilot"}, exists=lambda p: False))

    def test_no_copilot_anywhere_is_none(self) -> None:
        self.assertIsNone(acp.find_copilot({"PATH": "", "HOME": "/nowhere"}, exists=lambda p: False))

    def test_versions(self) -> None:
        self.assertEqual(acp.parse_version("GitHub Copilot CLI 1.0.121."), (1, 0, 121))
        self.assertFalse(acp.too_old("1.0.121"))
        self.assertTrue(acp.too_old("1.0.98"))
        self.assertTrue(acp.too_old(""))

    def test_the_command_always_carries_the_extension_flag(self) -> None:
        self.assertIn(acp.EXTENSION_FLAG, acp.command("copilot"))
        self.assertIn("--acp", acp.command("copilot"))

    def test_the_environment_names_the_providers_file_and_never_its_contents(self) -> None:
        env = acp.child_env({"PATH": "/bin", "COPILOT_PROVIDERS_CONFIG": "/old"}, Path("/h"), Path("/k/providers.json"))
        self.assertEqual(env["COPILOT_PROVIDERS_CONFIG"], "/k/providers.json")
        self.assertEqual(env["COPILOT_HOME"], "/h")
        self.assertNotIn("COPILOT_PROVIDERS_CONFIG", acp.child_env({"COPILOT_PROVIDERS_CONFIG": "/old"}, Path("/h"), None))

    def test_the_providers_file_state_reads_only_its_mode(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "p.json"
            self.assertFalse(acp.providers_state(path)["found"])
            path.write_text("{}")
            os.chmod(path, 0o600)
            self.assertEqual(acp.providers_state(path), {"path": str(path), "found": True, "private": True})
            if os.name != "nt":
                os.chmod(path, 0o644)
                self.assertFalse(acp.providers_state(path)["private"])


class AgentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = tempfile.mkdtemp(prefix="acp-")
        self.addCleanup(lambda: __import__("shutil").rmtree(self.folder, True))

    def test_a_call_gets_its_answer_and_an_error_carries_its_message_and_code(self) -> None:
        agent = fake({"no_effort": True}, self.folder)
        self.addCleanup(agent.close)
        self.assertEqual(agent.initialize()["agentInfo"]["version"], "1.0.121")
        session = agent.call("session/new", {"cwd": self.folder, "mcpServers": []})["sessionId"]
        with self.assertRaises(acp.AcpError) as caught:
            agent.call("session/set_config_option", {"sessionId": session, "configId": "reasoning_effort", "value": "high"})
        self.assertIn("does not support", str(caught.exception))
        self.assertEqual(caught.exception.code, -32602)

    def test_updates_and_requests_reach_the_handler_and_an_answer_goes_back(self) -> None:
        script = {"turns": {"go": [{"update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "hi"}}},
                                   {"ask": "session/request_permission", "params": {"options": [{"optionId": "allow_once", "kind": "allow_once"}]}}, {"stop": "end_turn"}]}}
        agent = fake(script, self.folder)
        self.addCleanup(agent.close)
        agent.initialize()
        session = agent.call("session/new", {"cwd": self.folder, "mcpServers": []})["sessionId"]
        done: "queue.Queue[Any]" = queue.Queue()
        agent.call_async("session/prompt", {"sessionId": session, "prompt": [{"type": "text", "text": "go"}]}, lambda result, error: done.put((result, error)))
        seen: List[Dict[str, Any]] = []
        while True:
            message = agent.got.get(timeout=10)  # type: ignore[attr-defined]
            seen.append(message)
            if message.get("method") == "session/request_permission":
                agent.respond(message["id"], {"outcome": {"outcome": "selected", "optionId": "allow_once"}})
                break
        result, error = done.get(timeout=10)
        self.assertIsNone(error)
        self.assertEqual(result["stopReason"], "end_turn")
        self.assertEqual(seen[0]["params"]["update"]["sessionUpdate"], "agent_message_chunk")

    def test_a_cancel_ends_the_turn_as_cancelled(self) -> None:
        agent = fake({"turns": {"slow": [{"sleep": 20}, {"stop": "end_turn"}]}}, self.folder)
        self.addCleanup(agent.close)
        agent.initialize()
        session = agent.call("session/new", {"cwd": self.folder, "mcpServers": []})["sessionId"]
        done: "queue.Queue[Any]" = queue.Queue()
        agent.call_async("session/prompt", {"sessionId": session, "prompt": [{"type": "text", "text": "slow"}]}, lambda result, error: done.put((result, error)))
        threading.Timer(0.3, lambda: agent.notify("session/cancel", {"sessionId": session})).start()
        result, error = done.get(timeout=10)
        self.assertEqual(result["stopReason"], "cancelled")

    def test_a_process_that_dies_ends_every_waiting_call_and_tells_the_handler(self) -> None:
        agent = fake({"turns": {"slow": [{"sleep": 30}]}}, self.folder)
        self.addCleanup(agent.close)
        agent.initialize()
        session = agent.call("session/new", {"cwd": self.folder, "mcpServers": []})["sessionId"]
        done: "queue.Queue[Any]" = queue.Queue()
        agent.call_async("session/prompt", {"sessionId": session, "prompt": [{"type": "text", "text": "slow"}]}, lambda result, error: done.put((result, error)))
        agent.notify("session/prompt", {"sessionId": session, "prompt": [{"type": "text", "text": "die"}]})
        result, error = done.get(timeout=10)
        self.assertIsInstance(error, acp.Closed)
        methods = []
        while True:
            message = agent.got.get(timeout=10)  # type: ignore[attr-defined]
            methods.append(message.get("method"))
            if message.get("method") == "_closed":
                break
        self.assertFalse(agent.alive())
        with self.assertRaises(acp.Closed):
            agent.call("session/list", {})

    def test_an_unknown_method_is_an_error_and_a_call_with_no_answer_in_time_says_so(self) -> None:
        agent = fake({"turns": {"x": [{"sleep": 5}]}}, self.folder)
        self.addCleanup(agent.close)
        agent.initialize()
        with self.assertRaises(acp.AcpError) as caught:
            agent.call("nothing/answers", {}, timeout=5)
        self.assertIn("method not found", str(caught.exception))
        with self.assertRaises(acp.AcpError) as caught:
            agent.call("session/prompt", {"sessionId": "none", "prompt": [{"type": "text", "text": "x"}]}, timeout=0.3)
        self.assertIn("no answer in", str(caught.exception))
        with mock.patch.object(acp.pace, "factor", return_value=3.0), self.assertRaises(acp.AcpError) as grown:  # (2026-12-24) on a slow computer a call that is not in GROWS keeps its limit ...
            agent.call("session/prompt", {"sessionId": "none", "prompt": [{"type": "text", "text": "x"}]}, timeout=0.1)
        self.assertIn("no answer in 0.1 s", str(grown.exception))
        with mock.patch.object(acp.pace, "factor", return_value=3.0), mock.patch.object(acp, "GROWS", ("session/prompt",)), self.assertRaises(acp.AcpError) as grown:
            agent.call("session/prompt", {"sessionId": "none", "prompt": [{"type": "text", "text": "x"}]}, timeout=0.1)
        self.assertIn("no answer in 0.3 s", str(grown.exception))  # ... and one that is in it grows

    def test_close_ends_the_process(self) -> None:
        agent = fake({}, self.folder)
        agent.initialize()
        agent.close()
        self.assertFalse(agent.alive())
        self.assertIsNotNone(agent.process.poll())


if __name__ == "__main__":
    unittest.main()
