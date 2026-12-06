"""The CLI way of the board (1.10): `cliway` picks the way and starts Copilot CLI behind its bridge; `vslink` uses it where it would use its own agent host."""

from __future__ import annotations

import json
import os
import sys
import time
import unittest
from pathlib import Path
from typing import Any, Dict
from unittest import mock

import support  # noqa: F401 - HARNESS_VSCODE_CLI=off, HARNESS_COPILOT_CLI=off
from taskcase import TaskCase

from core import acp, acpbridge, agenthost, ahp, config
from modules.task import cliway, vslink

FAKE = Path(__file__).resolve().parent / "data" / "fake_acp_agent.py"
FOUND = {"found": True, "path": "/x/copilot", "version": "1.0.121", "too_old": False, "off": False, "providers": {"found": False}}


def until(check: Any, seconds: float = 10.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.05)
    return False


class WayTests(TaskCase):
    def pick(self, value: Any) -> None:
        path = config.override_path(self.root, "user")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({cliway.WAY_KEY: value}))

    def test_the_host_way_is_the_default_and_anything_else_is_the_host_way(self) -> None:
        self.assertEqual(cliway.way(self.root, FOUND), {"way": "host", "chosen": "host", "why": ""})
        self.pick("something")
        self.assertEqual(cliway.way(self.root, FOUND)["way"], "host")

    def test_the_cli_way_is_used_only_when_copilot_cli_is_here_and_new_enough(self) -> None:
        self.pick("cli")
        self.assertEqual(cliway.way(self.root, FOUND), {"way": "cli", "chosen": "cli", "why": ""})
        self.assertEqual(cliway.way(self.root, dict(FOUND, found=False))["why"], "not-found")
        self.assertEqual(cliway.way(self.root, dict(FOUND, too_old=True)), {"way": "host", "chosen": "cli", "why": "too-old"})
        self.assertEqual(cliway.way(self.root, dict(FOUND, off=True))["why"], "off")

    def test_the_look_for_copilot_reads_no_file_of_the_key_and_says_off(self) -> None:
        found = cliway.copilot(self.root, {"HARNESS_COPILOT_CLI": "off", "HOME": str(self.root)}, version_of=lambda path: self.fail("no program is run when off"))
        self.assertEqual((found["found"], found["off"]), (False, True))
        self.assertEqual(set(found["providers"]), {"path", "found", "private"})


class CliHostTests(TaskCase):
    def host(self, environ: Dict[str, str], **kwargs: Any) -> cliway.CliHost:
        return cliway.CliHost(self.root, "/x/copilot", extra=lambda: {"SSL_CERT_FILE": "/ca.pem", agenthost.BOARD_VAR: "mark"}, environ=environ, **kwargs)

    def test_the_child_gets_the_boards_environment_its_own_home_and_the_path_of_the_key_file_only_when_there_is_one(self) -> None:
        keys = self.root / "providers.json"
        env = self.host({"PATH": "/bin", "HARNESS_COPILOT_PROVIDERS": str(keys), "VSCODE_IPC_HOOK": "x"}, identities=lambda: {"env": {"AZ_ID": "one"}, "mark": "m"})._env()
        self.assertEqual((env["SSL_CERT_FILE"], env[agenthost.BOARD_VAR], env["AZ_ID"]), ("/ca.pem", "mark", "one"))
        self.assertEqual(env["COPILOT_HOME"], str(acpbridge.home_of(self.root)))
        self.assertNotIn("COPILOT_PROVIDERS_CONFIG", env)
        self.assertNotIn("VSCODE_IPC_HOOK", env)
        keys.write_text("{}")
        env = self.host({"PATH": "/bin", "HARNESS_COPILOT_PROVIDERS": str(keys)})._env()
        self.assertEqual(env["COPILOT_PROVIDERS_CONFIG"], str(keys))

    def test_a_start_that_fails_is_a_state_with_its_reason_and_wait_says_not_ready(self) -> None:
        class Broken:
            def __init__(self, *args: Any) -> None:
                pass

            def start(self) -> None:
                raise acp.AcpError("refused", -32000)

            def close(self) -> None:
                pass

        host = self.host({}, bridge_factory=Broken)
        self.assertEqual(host.start()["state"], "failed")
        self.assertIn("refused", host.status()["why"])
        with self.assertRaises(ahp.NotReady) as caught:
            host.wait_ready(1)
        self.assertEqual(caught.exception.why, "cli-failed")

    def test_a_windows_account_cannot_be_held_on_this_way(self) -> None:
        host = self.host({}, identities=lambda: {"env": {}, "netonly": ("a", "b"), "mark": "m"}, bridge_factory=lambda *a: self.fail("nothing starts"))
        self.assertEqual(host.start()["state"], "failed")


class LinkTests(TaskCase):
    """The board's own link, on the CLI way, against the stand-in for `copilot --acp`."""

    def setUp(self) -> None:
        super().setUp()
        path = config.override_path(self.root, "user")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({cliway.WAY_KEY: "cli"}))
        script = self.root / "script.json"
        script.write_text(json.dumps({"turns": {}}))
        self.log = self.root / "agent.jsonl"
        fake_env = {"FAKE_ACP_SCRIPT": str(script), "FAKE_ACP_LOG": str(self.log)}

        def bridge(root: Path, program: str, env: Dict[str, str]) -> acpbridge.Bridge:
            self.env = env
            return acpbridge.Bridge(root, program, dict(env, **fake_env), argv=[sys.executable, str(FAKE)], load_after=0.2)

        def host_for(root: Path, program: str) -> cliway.CliHost:
            return cliway.CliHost(root, program, extra=lambda: {agenthost.BOARD_VAR: agenthost.board_mark(root)}, bridge_factory=bridge, environ=dict(os.environ))

        for patcher in (mock.patch.object(cliway, "copilot", return_value=dict(FOUND)), mock.patch.object(cliway, "host_for", side_effect=host_for)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.link = vslink.VsLink(self.root, turn=0.05, backoff=ahp.Backoff(0.05, 0.2))
        self.addCleanup(self.link.stop)

    def test_the_link_connects_through_copilot_cli_reads_no_token_and_lists_its_models(self) -> None:
        with mock.patch.object(vslink.ghauth, "token", side_effect=AssertionError("no token of gh is read on the CLI way")):
            self.link.start()
            self.assertTrue(until(lambda: self.link.ready), "the link is ready")
        self.assertIsInstance(self.link.own, cliway.CliHost)
        self.assertEqual(self.link.host_state()["way"], "cli")
        self.assertEqual(self.link.signin_state()["state"], "cli")
        self.assertTrue(until(lambda: any(model.get("id") == "anthropic/claude-haiku-5-5" for model in self.link.model_list())), "Copilot CLI's models are the board's")
        self.assertEqual(self.env[agenthost.BOARD_VAR], agenthost.board_mark(self.root), "the gate takes its calls for the board's")
        self.assertEqual(self.link.trust, "declared")

    def test_a_chat_made_by_the_board_runs_its_first_turn_on_copilot_cli(self) -> None:
        self.link.start()
        self.assertTrue(until(lambda: self.link.ready))
        with mock.patch.object(self.link, "create_blocked", return_value=""):
            made = self.link.create({"name": "", "kind": "dev", "source": "", "lang": "en", "permission": "default", "model": {"id": "anthropic/claude-haiku-5-5"}, "approve": "default"}, "hello there")
        self.assertTrue(made.get("session", "").startswith("ahp-session:/"), made)
        sent = lambda: [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []  # noqa: E731
        self.assertTrue(until(lambda: any(item.get("method") == "session/prompt" for item in sent())), "the first message reached Copilot CLI")
        prompt = next(item for item in sent() if item.get("method") == "session/prompt")
        self.assertIn("hello there", json.dumps(prompt["params"]["prompt"]))
        self.assertEqual([item["params"]["modelId"] for item in sent() if item.get("method") == "session/set_model"][:1], ["anthropic/claude-haiku-5-5"])

    def test_switching_back_to_the_host_way_stops_copilot_cli(self) -> None:
        self.link.start()
        self.assertTrue(until(lambda: self.link.ready))
        cli = self.link.own
        config.override_path(self.root, "user").write_text(json.dumps({cliway.WAY_KEY: "host"}))
        with mock.patch.object(vslink.agenthost, "Host") as made:
            self.link.own_host()
        self.assertFalse(cli.alive(), "Copilot CLI ended")
        self.assertIs(self.link.own, made.return_value)


if __name__ == "__main__":
    unittest.main()
