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

from test_boardserve import ServeCase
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


class Picks(TaskCase):
    def pick(self, value: Any) -> None:
        path = config.override_path(self.root, "user")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({cliway.WAY_KEY: value}))


class WayTests(Picks):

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
        self.addCleanup(self.link.stop_host)  # runs first: the board stops its own host apart from the link, and so does this test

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


class CliStub:
    """What `Ready` reads of the link on the CLI way."""

    def __init__(self, host: Dict[str, Any], models: Any = (), ready: bool = True) -> None:
        self.host, self.models, self.up = host, list(models), ready
        self.waiting_for: list = []

    def host_state(self) -> Dict[str, Any]:
        return dict(self.host)

    def status(self) -> Dict[str, Any]:
        return {"ready": self.up}

    def model_list(self) -> list:
        return list(self.models)

    def installed(self) -> Dict[str, Any]:
        raise AssertionError("the CLI way needs no VS Code")

    def login_state(self) -> Dict[str, Any]:
        raise AssertionError("the CLI way needs no sign-in of the board's")


class ReadyLineTests(Picks):
    """Settings, You, Copilot and the Enter screen read the copilot line of `/api/ready`."""

    def setUp(self) -> None:
        super().setUp()
        patcher = mock.patch.object(cliway, "copilot", return_value=dict(FOUND, providers={"path": "/k/providers.json", "found": True, "private": True}))
        patcher.start()
        self.addCleanup(patcher.stop)

    def line(self, link: Any) -> Dict[str, Any]:
        from modules.task import ready  # noqa: PLC0415

        check = ready.Ready(self.root, link, lambda _root: {"errors": 0, "first": "", "failed": ""})
        return check.copilot({"state": "ok"})

    def test_a_ready_cli_way_counts_the_models_of_each_source_and_needs_neither_vs_code_nor_gh(self) -> None:
        self.pick("cli")
        found = self.line(CliStub({"state": "ready", "version": "1.0.121"}, [{"id": "anthropic/x", "source": "byok"}, {"id": "a", "source": "copilot"}, {"id": "b", "source": "copilot"}]))
        self.assertEqual((found["state"], found["way"], found["byok"], found["copilot"], found["n"]), ("ok", "cli", 1, 2, 3))
        self.assertEqual(found["providers"], {"path": "/k/providers.json", "found": True, "private": True})
        self.assertEqual(found["cliway"]["chosen"], "cli")

    def test_a_chat_with_no_extension_stops_the_way_and_a_stopped_cli_says_why(self) -> None:
        self.pick("cli")
        found = self.line(CliStub({"state": "ready", "unguarded": 1}, [{"id": "a", "source": "copilot"}]))
        self.assertEqual((found["state"], found["why"]), ("fail", "cli-unguarded"))
        found = self.line(CliStub({"state": "failed", "why": "Closed: ended"}))
        self.assertEqual((found["state"], found["why"], found["detail"]), ("fail", "cli-failed", "Closed: ended"))
        self.assertEqual(self.line(CliStub({"state": "stopped"}))["why"], "cli-starting")

    def test_on_the_host_way_the_switch_is_offered_only_where_copilot_cli_is(self) -> None:
        from test_board_enter import StubLink  # noqa: PLC0415

        link = StubLink({"ready": True, "bound": 0, "unbound": 0, "why": "ok"})
        link.waiting_for = ["fix-it"]
        with mock.patch.object(cliway, "copilot", return_value=dict(FOUND)):
            found = self.line(link)
        self.assertEqual(found["cliway"]["way"], "host")
        self.assertEqual(found["cliway"]["min"], "1.0.121")
        self.assertEqual(found["cliway"]["waiting"], ["fix-it"])
        with mock.patch.object(cliway, "copilot", return_value=dict(FOUND, found=False, path="", version="")):
            self.assertNotIn("cliway", self.line(link), "a computer with no Copilot CLI shows today's card")

    def test_a_cli_way_that_cannot_run_here_runs_the_host_way_and_says_why(self) -> None:
        from test_board_enter import StubLink  # noqa: PLC0415

        self.pick("cli")
        with mock.patch.object(cliway, "copilot", return_value=dict(FOUND, too_old=True, version="1.0.98")):
            found = self.line(StubLink({"ready": True, "bound": 0, "unbound": 0, "why": "ok"}))
        self.assertNotEqual(found.get("way"), "cli")
        self.assertEqual((found["cliway"]["chosen"], found["cliway"]["way"], found["cliway"]["why"]), ("cli", "host", "too-old"))


class EnterButtonTests(TaskCase):
    """The Enter screen's one button on the CLI way (prototype F)."""

    def button(self, copilot: Dict[str, Any]) -> Dict[str, Any]:
        from modules.task import ready  # noqa: PLC0415

        check = ready.Ready(self.root, CliStub({"state": "ready"}), lambda _root: {"errors": 0, "first": "", "failed": ""})
        checks = [{"id": "setup", "state": "ok"}, {"id": "paired", "state": "ok"}, {"id": "doctor", "state": "ok"}, dict(copilot, id="copilot")]
        return check.button(checks, all(line["state"] == "ok" for line in checks))

    def test_starting_stopped_no_extension_and_ready(self) -> None:
        from core import messages  # noqa: PLC0415

        starting = self.button({"state": "wait", "why": "cli-starting"})
        self.assertEqual((starting["kind"], starting["off"], starting["label"]), ("wait", True, messages.text("ready.btn.cli.starting")))
        stopped = self.button({"state": "fail", "why": "cli-failed", "detail": "Closed: ended"})
        self.assertEqual((stopped["kind"], stopped["detail"]), ("restart-host", "Closed: ended"))
        unguarded = self.button({"state": "fail", "why": "cli-unguarded"})
        self.assertEqual((unguarded["kind"], unguarded["detail"]), ("restart-host", messages.text("board.enter.m.copilot.cli-unguarded")))
        self.assertEqual(self.button({"state": "ok", "why": "ok", "n": 3})["kind"], "enter")


class SwitchTests(TaskCase):
    """The person picks the other way: the board switches once no chat works (the sweep of `boardserve`)."""

    def test_a_running_host_of_the_other_way_is_stale_and_its_restart_stops_it(self) -> None:
        link = vslink.VsLink(self.root, enabled=False)
        old = mock.Mock()
        link.own, link.own_way = old, "host"
        with mock.patch.object(cliway, "way", return_value={"way": "cli", "chosen": "cli", "why": ""}):
            self.assertTrue(link.host_stale())
            self.assertEqual(link.restart_host(), {"state": "switched"})
        old.stop.assert_called_once()
        old.restart.assert_not_called()

    def test_the_board_keeps_the_pick_in_the_persons_own_file_and_says_whom_it_waits_for(self) -> None:
        from modules.task import boardserve  # noqa: PLC0415

        board = boardserve.Board(self.root, False, 0, [])
        self.addCleanup(board.link.stop)
        with mock.patch.object(board, "apply_local", return_value={"state": "waiting", "busy": ["fix-it"]}):
            answer = board.set_language({"copilot_way": "cli"})
        self.assertEqual(answer, {"copilot_way": "cli", "switch": {"state": "waiting", "busy": ["fix-it"]}})
        self.assertEqual(json.loads(config.override_path(self.root, "user").read_text())[cliway.WAY_KEY], "cli")
        with self.assertRaises(Exception):
            board.set_language({"copilot_way": "elsewhere"})


class NotOnThisWayTests(TaskCase):
    def test_withdraw_and_rewind_refuse_on_the_cli_way_and_touch_nothing(self) -> None:
        link = vslink.VsLink(self.root, enabled=False)
        link.own_way = "cli"
        host = mock.Mock()
        restore = mock.Mock()
        job = vslink.Job("undo", "t")
        with self.assertRaises(vslink.Refused) as caught:
            link._undo(host, job, "ahp-chat:/x", {"state": {"activeTurn": {"id": "turn-1"}}})
        self.assertEqual(caught.exception.why, "cli")
        job = vslink.Job("rewind", "t", plan={"at": "2026-12-06T10:00:00Z", "restore": restore})
        with self.assertRaises(vslink.Refused):
            link._rewind(host, job, "ahp-chat:/x", {"state": {}})
        self.assertEqual(host.mock_calls, [], "no stop, no read, no cut")
        restore.assert_not_called()


class TurnCostTests(unittest.TestCase):
    """1.10, step 6: a turn's estimate on the API key reaches the receipt and the round's title, from the board's memory and from the stream file."""

    COST = {"usd": 0.003655, "calls": 2, "unpriced": 0}

    def test_from_memory_and_from_the_file(self) -> None:
        from modules.task import chatstream

        usage = {"inputTokens": 26255, "outputTokens": 9, "_meta": {"harness.cost": dict(self.COST), "vscode.modelCall": {"sdkSessionId": "s"}}}
        self.assertEqual(vslink.turn_cost(usage), self.COST)
        kept = chatstream._end_record("c", "t", "complete", 10, usage)["usage"]
        self.assertEqual(kept["cost"], self.COST)
        self.assertEqual(vslink.turn_cost(kept), self.COST)

    def test_none_on_the_host_way(self) -> None:
        from modules.task import chatstream

        usage = {"inputTokens": 100, "outputTokens": 9, "_meta": {"vscode.modelCall": {"sdkSessionId": "s"}}}
        self.assertIsNone(vslink.turn_cost(usage))
        self.assertNotIn("cost", chatstream._end_record("c", "t", "complete", 10, usage)["usage"])
        self.assertIsNone(vslink.turn_cost({"_meta": {"harness.cost": {"usd": None, "calls": 0, "unpriced": 0}}}))

    def test_the_round_takes_the_turn_it_shows(self) -> None:
        done = {"id": "t1", "usage": {"_meta": {"harness.cost": dict(self.COST)}}}
        self.assertEqual(vslink.with_cost({"calls": 3, "credits": None}, {"turns": [done], "activeTurn": None})["cost"], self.COST)
        running = {"id": "t2", "usage": {"_meta": {}}}
        self.assertNotIn("cost", vslink.with_cost({"calls": 0, "credits": None}, {"turns": [done], "activeTurn": running}))


class WayOverHttpTests(ServeCase):
    """The page's own request (Settings, Chats run through): the real T7 found that the answer was a 409 although the way had been changed (the handler read a language the answer does not name)."""

    def test_the_page_changes_the_way_and_gets_the_answer(self) -> None:
        cookie = self.pair()
        from modules.task import boardserve  # noqa: PLC0415

        with mock.patch.object(boardserve.Board, "apply_local", return_value={"state": "switched"}):
            status, data, _ = self.request("POST", "/api/language", {"copilot_way": "cli"}, cookie=cookie)
        self.assertEqual(status, 200, data)
        self.assertEqual(data["result"], {"copilot_way": "cli", "switch": {"state": "switched"}})
        self.assertEqual(json.loads(config.override_path(self.root, "user").read_text())[cliway.WAY_KEY], "cli")


if __name__ == "__main__":
    unittest.main()
