"""The CLI way (1.10, step 7): what happens to a chat when the board lets it go, takes it back, starts again, or the person changes the way.

Scenarios against the stand-in for `copilot --acp`, which keeps its sessions on disk as Copilot CLI does (`session-state/<id>/` of COPILOT_HOME)."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Callable, Dict, List
from unittest import mock

import support  # noqa: F401 - HARNESS_VSCODE_CLI=off, HARNESS_COPILOT_CLI=off
from taskcase import SESSION, TASK, TaskCase

from core import acpbridge, agenthost, ahp, config
from modules.task import chatlink, chatstream, cliway, vslink

FAKE = Path(__file__).resolve().parent / "data" / "fake_acp_agent.py"
FOUND = {"found": True, "path": "/x/copilot", "version": "1.0.121", "too_old": False, "off": False, "providers": {"found": False}}
SCRIPT = {"turns": {"slow": [{"update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "working"}}}, {"sleep": 30}, {"stop": "end_turn"}]}}


def until(check: Any, seconds: float = 10.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.05)
    return False


class Board:
    """One run of the board's side of a bridge: the connection, and the chats as the board would hold them."""

    def __init__(self, case: unittest.TestCase, root: Path, log: Path) -> None:
        self.case, self.log = case, log
        script = root / "script.json"
        script.write_text(json.dumps(SCRIPT))
        env = dict(os.environ, FAKE_ACP_SCRIPT=str(script), FAKE_ACP_LOG=str(log), COPILOT_HOME=str(acpbridge.home_of(root)))
        self.bridge = acpbridge.Bridge(root, "copilot", env, argv=[sys.executable, str(FAKE)], load_after=0.2)
        self.bridge.start()
        self.link = self.bridge.connect()
        self.chats: Dict[str, Dict[str, Any]] = {}

    def close(self) -> None:
        self.bridge.close()

    def sent(self) -> List[str]:
        return [str(json.loads(line).get("method") or "") for line in self.log.read_text().splitlines() if line.strip()] if self.log.exists() else []

    def closed(self, made: Dict[str, str]) -> bool:
        """Did Copilot CLI get a `session/close` for this chat's session?"""
        sid = self.bridge.sessions[made["session"]].sid
        lines = [json.loads(line) for line in self.log.read_text().splitlines() if line.strip()] if self.log.exists() else []
        return any(item.get("method") == "session/close" and (item.get("params") or {}).get("sessionId") == sid for item in lines)

    def pump(self, done: Callable[[], bool], seconds: float = 10.0) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            note = self.link.next_notice(0.1)
            while note is not None:
                if note.get("method") == "action" and note["params"]["channel"] in self.chats:
                    ahp.reduce_chat(self.chats[note["params"]["channel"]], note["params"]["action"], keep=10)
                note = self.link.next_notice(0.0)
            if done():
                return
        self.case.fail("timed out; chats: " + json.dumps(self.chats)[:1500] + " sent: " + str(self.sent()))

    def listed(self) -> Dict[str, Dict[str, Any]]:
        return {item["resource"]: item for item in self.link.call("listSessions", {}, timeout=20)["items"]}

    def make(self, name: str) -> Dict[str, str]:
        resource = "ahp-session:/" + name
        self.link.call("createSession", {"channel": resource, "provider": ahp.LOCAL_PROVIDER, "config": {"mode": "interactive", "autoApprove": "default"}}, timeout=20)
        return self.hold(resource)

    def hold(self, resource: str) -> Dict[str, str]:
        chat = self.link.subscribe(resource)["defaultChat"]
        self.chats[chat] = ahp.trimmed(self.link.subscribe(chat))
        return {"session": resource, "chat": chat}

    def drop(self, made: Dict[str, str]) -> None:
        self.link.unsubscribe(made["chat"])
        self.link.unsubscribe(made["session"])
        self.chats.pop(made["chat"], None)

    def say(self, chat: str, turn: str, text: str) -> None:
        self.link.dispatch(chat, {"type": "chat/turnStarted", "turnId": turn, "startedAt": ahp.utc_stamp(), "message": {"text": text, "origin": {"kind": "user"}}})

    def turns(self, chat: str) -> List[Dict[str, Any]]:
        return [turn for turn in self.chats[chat].get("turns") or [] if isinstance(turn, dict)]

    def ended(self, chat: str, count: int) -> Callable[[], bool]:
        return lambda: self.chats[chat].get("activeTurn") is None and len(self.turns(chat)) >= count


class BoardCase(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="clisess-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.runs = 0

    def board(self, root: Any = None) -> Board:
        self.runs += 1
        one = Board(self, Path(root or self.root), self.root / ("agent-%d.jsonl" % self.runs))
        self.addCleanup(one.close)
        return one


class LetGoTests(BoardCase):
    def test_a_chat_nobody_holds_is_closed_and_taken_back_with_the_same_turns(self) -> None:
        board = self.board()
        made = board.make("one")
        board.say(made["chat"], "turn-a", "first question")
        board.pump(board.ended(made["chat"], 1))
        board.say(made["chat"], "turn-b", "second question")
        board.pump(board.ended(made["chat"], 2))
        board.drop(made)
        self.assertTrue(until(lambda: board.closed(made)), "let go: Copilot CLI closes the session (its extension process ends)")
        self.assertNotIn("session/load", board.sent())

        again = board.hold(made["session"])
        board.pump(lambda: "session/load" in board.sent() and board.bridge.sessions[made["session"]].loaded)
        board.chats[again["chat"]] = ahp.trimmed(board.link.subscribe(again["chat"]))  # what the board reads when it holds the chat
        self.assertEqual([turn["id"] for turn in board.turns(again["chat"])], ["turn-a", "turn-b"], "the history keeps the ids of the board's turns: no second copy")
        self.assertEqual([(turn.get("message") or {}).get("text") for turn in board.turns(again["chat"])], ["first question", "second question"])
        self.assertEqual(board.turns(again["chat"])[1]["responseParts"][0]["content"], "ok")

    def test_a_message_to_a_chat_let_go_loads_it_first(self) -> None:
        board = self.board()
        made = board.make("one")
        board.say(made["chat"], "turn-a", "first question")
        board.pump(board.ended(made["chat"], 1))
        board.drop(made)
        self.assertTrue(until(lambda: board.closed(made)))
        board.chats[made["chat"]] = {"turns": [], "activeTurn": None}
        board.say(made["chat"], "turn-b", "second question")  # the board sends without waiting for the load (a send takes the chat itself)
        self.assertTrue(until(lambda: board.sent().count("session/prompt") == 2), board.sent())
        methods = board.sent()
        self.assertLess(methods.index("session/load"), len(methods) - 1 - methods[::-1].index("session/prompt"), "loaded before the prompt")
        self.assertTrue(until(lambda: [turn["id"] for turn in board.bridge.sessions[made["session"]].state["turns"]] == ["turn-a", "turn-b"]), board.bridge.sessions[made["session"]].state["turns"])

    def test_a_chat_that_works_or_waits_is_not_closed(self) -> None:
        board = self.board()
        made = board.make("one")
        board.say(made["chat"], "turn-a", "slow")
        board.pump(lambda: board.chats[made["chat"]].get("activeTurn") is not None)
        board.drop(made)
        time.sleep(1.0)
        self.assertFalse(board.closed(made), "a turn runs: the session stays")


class RestartTests(BoardCase):
    def test_after_a_restart_the_chat_is_at_its_address_and_its_history_has_the_same_ids(self) -> None:
        first = self.board()
        made = first.make("kept")
        first.say(made["chat"], "turn-a", "first question")
        first.pump(first.ended(made["chat"], 1))
        before = first.turns(made["chat"])[0]
        first.close()

        second = self.board()
        self.assertIn(made["session"], second.listed(), "the address the board chose outlives the process")
        again = second.hold(made["session"])
        self.assertEqual(again["chat"], made["chat"])
        self.assertEqual(ahp.sdk_ids(second.chats[again["chat"]]), {second.bridge.sessions[made["session"]].sid}, "before the load: the Copilot id, on a turn the board's record has")
        self.assertEqual([turn["id"] for turn in second.turns(again["chat"])], ["turn-a"], "the turn that stands for the history is the first turn of the board: nothing new to write down")
        second.pump(lambda: second.bridge.sessions[made["session"]].loaded)
        second.chats[again["chat"]] = ahp.trimmed(second.link.subscribe(again["chat"]))
        self.assertEqual([turn["id"] for turn in second.turns(again["chat"])], ["turn-a"])
        loaded = second.turns(again["chat"])[0]
        self.assertTrue(before["startedAt"])
        self.assertEqual([loaded.get(key) for key in ("startedAt", "duration", "usage")], [before.get(key) for key in ("startedAt", "duration", "usage")], "the page showed the time of the load, no model and no cost")
        second.say(again["chat"], "turn-b", "second question")
        second.pump(second.ended(again["chat"], 2))
        self.assertEqual([turn["id"] for turn in second.turns(again["chat"])], ["turn-a", "turn-b"])

    def test_the_turn_that_ran_when_the_board_stopped_is_cut_and_the_chat_goes_on(self) -> None:
        first = self.board()
        made = first.make("cut")
        first.say(made["chat"], "turn-a", "slow")
        first.pump(lambda: first.chats[made["chat"]].get("activeTurn") is not None and "session/prompt" in first.sent())
        first.close()  # the process ends with the board: the turn is cut (accepted for this way)

        second = self.board()
        self.assertIn(made["session"], second.listed())
        again = second.hold(made["session"])
        second.pump(lambda: second.bridge.sessions[made["session"]].loaded)
        second.chats[again["chat"]] = ahp.trimmed(second.link.subscribe(again["chat"]))
        self.assertIsNone(second.chats[again["chat"]].get("activeTurn"), "no turn runs after the restart")
        self.assertEqual([(turn["id"], turn["state"]) for turn in second.turns(again["chat"])], [("turn-a", "complete")], "the cut turn is in the history under its own id")
        second.say(again["chat"], "turn-b", "and now")
        second.pump(second.ended(again["chat"], 2))

    def test_a_session_whose_folder_is_gone_is_not_listed(self) -> None:
        first = self.board()
        made = first.make("gone")
        sid = first.bridge.sessions[made["session"]].sid
        first.close()
        shutil.rmtree(acpbridge.home_of(self.root) / "session-state" / sid)
        self.assertNotIn(made["session"], self.board().listed())


class HistoryIdTests(unittest.TestCase):
    def test_a_replayed_message_takes_the_turn_of_the_boards_prompt_in_order(self) -> None:
        prompts = [("t1", "go on"), ("t2", "go on"), ("", "wait, also this"), ("t3", "thanks")]
        replayed = [("x1", "go on"), ("x2", "go on"), ("x3", "wait, also this"), ("x4", "thanks")]
        ids = acpbridge.history_ids("sid-12345", replayed, prompts)
        self.assertEqual([ids["x1"], ids["x2"], ids["x4"]], ["t1", "t2", "t3"])
        self.assertTrue(ids["x3"].startswith("history-"), "a message added to a running turn has no turn of its own on the board")
        self.assertEqual(ids, acpbridge.history_ids("sid-12345", replayed, prompts), "the same at every load")

    def test_a_message_the_board_did_not_send_gets_an_id_of_its_own_that_stays(self) -> None:
        replayed = [("x1", "typed in a terminal"), ("x2", "typed in a terminal"), ("x3", "from the board")]
        ids = acpbridge.history_ids("sid-12345", replayed, [("t9", "from the board")])
        self.assertEqual(ids["x3"], "t9")
        self.assertEqual(len({ids["x1"], ids["x2"]}), 2, "twice the same text: two turns")
        self.assertNotEqual(ids["x1"], acpbridge.history_ids("sid-other1", replayed, [])["x1"], "another session, another id")

    def test_a_history_cut_short_at_the_front_still_matches_forward_and_never_gives_one_id_twice(self) -> None:
        prompts = [("t1", "a"), ("t2", "b"), ("t3", "a")]
        ids = acpbridge.history_ids("sid-12345", [("x1", "b"), ("x2", "a"), ("x3", "a")], prompts)
        self.assertEqual((ids["x1"], ids["x2"]), ("t2", "t3"))
        self.assertTrue(ids["x3"].startswith("history-"))

    def test_the_file_of_prompts_is_read_bounded_and_a_bad_line_is_skipped(self) -> None:
        home = Path(tempfile.mkdtemp(prefix="turns-"))
        self.addCleanup(shutil.rmtree, home, True)
        (home / acpbridge.TURNS_DIR).mkdir()
        (home / acpbridge.TURNS_DIR / "sid-12345.jsonl").write_text('{"turn": "t1", "lead": "a"}\nnot json\n{"lead": "no turn"}\n{"turn": "", "lead": "b"}\n')
        self.assertEqual(acpbridge.read_prompts(home, "sid-12345"), [("t1", "a"), ("", "b")])
        self.assertEqual(acpbridge.read_prompts(home, "../sid-12345"), [], "an id that is no folder name reads nothing")


class CarryTests(BoardCase):
    """The person changes the way: the session folders of the open tasks' chats go to the other home."""

    def setUp(self) -> None:
        super().setUp()
        self.host = self.root / "person-home"  # stands for ~/.copilot
        self.cli = acpbridge.home_of(self.root)

    def session(self, home: Path, sid: str, text: str = "x", age: float = 0.0) -> Path:
        folder = home / "session-state" / sid
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "events.jsonl").write_text(text)
        if age:
            os.utime(folder / "events.jsonl", (time.time() - age, time.time() - age))
        return folder

    def test_to_the_cli_way_the_folder_is_copied_and_the_chat_keeps_its_address(self) -> None:
        self.session(self.host, "copilot-id-1", "host record")
        out = cliway.carry(self.root, "cli", [("ahp-session:/board-address", "copilot-id-1")], host=self.host)
        self.assertEqual([(row["id"], row["did"]) for row in out], [("copilot-id-1", "copied")])
        self.assertEqual((self.cli / "session-state" / "copilot-id-1" / "events.jsonl").read_text(), "host record")
        self.assertTrue((self.host / "session-state" / "copilot-id-1").is_dir(), "the one left stays")
        self.assertEqual(json.loads((self.cli / acpbridge.MAP_FILE).read_text()), {"ahp-session:/board-address": "copilot-id-1"})
        self.assertEqual(json.loads((self.cli / cliway.CARRIED_FILE).read_text())["to"], "cli")

    def test_a_folder_already_there_is_replaced_only_by_a_newer_record(self) -> None:
        self.session(self.host, "copilot-id-1", "older", age=600)
        self.session(self.cli, "copilot-id-1", "newer on the cli way")
        self.assertEqual(cliway.carry(self.root, "cli", [("", "copilot-id-1")], host=self.host)[0]["did"], "kept")
        self.assertEqual((self.cli / "session-state" / "copilot-id-1" / "events.jsonl").read_text(), "newer on the cli way")
        self.assertEqual(cliway.carry(self.root, "host", [("", "copilot-id-1")], host=self.host)[0]["did"], "copied", "back to the host way: the chat went on over here")
        self.assertEqual((self.host / "session-state" / "copilot-id-1" / "events.jsonl").read_text(), "newer on the cli way")
        self.assertEqual(sorted(item.name for item in (self.host / "session-state").iterdir()), ["copilot-id-1"], "nothing left beside it")

    def test_to_the_host_way_a_chat_the_board_made_is_found_by_its_address(self) -> None:
        self.session(self.cli, "copilot-id-2", "made on the cli way")
        self.cli.mkdir(parents=True, exist_ok=True)
        (self.cli / acpbridge.MAP_FILE).write_text(json.dumps({"ahp-session:/made-here": "copilot-id-2"}))
        out = cliway.carry(self.root, "host", [("ahp-session:/made-here", "")], host=self.host)
        self.assertEqual([(row["id"], row["did"]) for row in out], [("copilot-id-2", "copied")])
        self.assertTrue((self.host / "session-state" / "copilot-id-2" / "events.jsonl").is_file())

    def test_what_is_not_a_session_folder_is_left_alone(self) -> None:
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "secret").write_text("s")
        (self.host / "session-state").mkdir(parents=True)
        os.symlink(outside, self.host / "session-state" / "linked-id-1")
        out = cliway.carry(self.root, "cli", [("", "../outside"), ("", "linked-id-1"), ("", "no-such-id-1"), ("", "")], host=self.host)
        self.assertEqual([(row["id"], row["did"]) for row in out], [("../outside", "refused"), ("linked-id-1", "missing"), ("no-such-id-1", "missing")])
        self.assertFalse((self.cli / "session-state").exists(), "nothing was copied")

    def test_a_chat_of_the_other_way_is_listed_at_the_boards_address_and_goes_on(self) -> None:
        other = Path(tempfile.mkdtemp(prefix="clisess-other-"))
        self.addCleanup(shutil.rmtree, other, True)
        there = self.board(other)  # stands for the host way: another home that holds the session
        made = there.make("on-the-other-way")
        there.say(made["chat"], "turn-a", "first question")
        there.pump(there.ended(made["chat"], 1))
        sid = there.bridge.sessions[made["session"]].sid
        there.close()

        out = cliway.carry(self.root, "cli", [("ahp-session:/the-tasks-chat", sid)], host=acpbridge.home_of(other))
        self.assertEqual(out[0]["did"], "copied")
        here = self.board()
        self.assertIn("ahp-session:/the-tasks-chat", here.listed())
        again = here.hold("ahp-session:/the-tasks-chat")
        self.assertEqual(ahp.sdk_ids(here.chats[again["chat"]]), {sid}, "the task's session id is the chat's: the binding by id holds too")
        here.pump(lambda: here.bridge.sessions["ahp-session:/the-tasks-chat"].loaded)
        here.chats[again["chat"]] = ahp.trimmed(here.link.subscribe(again["chat"]))
        self.assertEqual([(turn.get("message") or {}).get("text") for turn in here.turns(again["chat"])], ["first question"])
        here.say(again["chat"], "turn-b", "second question")
        here.pump(here.ended(again["chat"], 2))


class LinkCase(TaskCase):
    """The board's own link on the CLI way, with a task."""

    def setUp(self) -> None:
        super().setUp()
        self.new()
        path = config.override_path(self.root, "user")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({cliway.WAY_KEY: "cli"}))
        script = self.root / "script.json"
        script.write_text(json.dumps(SCRIPT))
        self.log = self.root / "agent.jsonl"
        fake_env = {"FAKE_ACP_SCRIPT": str(script), "FAKE_ACP_LOG": str(self.log)}
        self.person = self.root / "person-home"

        def bridge(root: Path, program: str, env: Dict[str, str]) -> acpbridge.Bridge:
            return acpbridge.Bridge(root, program, dict(env, **fake_env), argv=[sys.executable, str(FAKE)], load_after=0.2)

        def host_for(root: Path, program: str) -> cliway.CliHost:
            return cliway.CliHost(root, program, extra=lambda: {agenthost.BOARD_VAR: agenthost.board_mark(root)}, bridge_factory=bridge, environ=dict(os.environ))

        for patcher in (mock.patch.object(cliway, "copilot", return_value=dict(FOUND)), mock.patch.object(cliway, "host_for", side_effect=host_for),
                        mock.patch.object(cliway, "host_home", return_value=self.person)):  # never the real ~/.copilot
            patcher.start()
            self.addCleanup(patcher.stop)

    def link(self) -> vslink.VsLink:
        one = vslink.VsLink(self.root, turn=0.05, backoff=ahp.Backoff(0.05, 0.2))
        self.addCleanup(one.stop)
        self.addCleanup(one.stop_host)
        one.start()
        self.assertTrue(until(lambda: one.ready), "the link is ready")
        return one

    def sent(self) -> List[str]:
        return [str(json.loads(line).get("method") or "") for line in self.log.read_text().splitlines() if line.strip()] if self.log.exists() else []

    def stream_turns(self, chat: str) -> List[str]:
        return [turn["id"] for turn in chatstream.read(self.root, TASK, chat)["turns"]]

    def written(self, chat: str) -> Dict[str, int]:
        """How often each turn of the chat was announced in the task's stream file, read as it is (`chatstream.read` merges by id and would hide a second copy)."""
        found: Dict[str, int] = {}
        for line in chatstream.stream_file(self.root, TASK).read_text().splitlines():
            record = json.loads(line)
            if record.get("k") == "turn" and record.get("chat") == chat:
                found[record["turn"]] = found.get(record["turn"], 0) + 1
        return found

    def in_use(self, link: vslink.VsLink) -> None:
        """As after a turn a moment ago (the session's own time in the real list): the link holds the task's chat, so the bridge loads it."""
        with link.lock:
            for task in link.bound:
                link.used_at[task] = time.monotonic()

    def made_and_bound(self, link: vslink.VsLink) -> Dict[str, Any]:
        with mock.patch.object(link, "create_blocked", return_value=""):
            made = link.create({"name": "", "kind": "dev", "source": "", "lang": "en", "permission": "default", "model": {"id": "anthropic/claude-haiku-5-5"}, "approve": "default"}, "hello there")
        self.assertTrue(until(lambda: "session/prompt" in self.sent()), "the first message reached Copilot CLI")
        chatlink.keep(self.root, TASK, {"session": made["session"], "chat": made["chat"], "title": "", "how": "board", "bound_at": "x", "was": SESSION})  # as the board writes it for a chat it made to go on with a task
        self.assertTrue(until(lambda: link.status()["bound"] == 1), link.status())
        self.assertTrue(until(lambda: len(self.stream_turns(made["chat"])) == 1), "the board's record of the task holds the first turn")
        return made


class LinkRestartTests(LinkCase):
    def test_a_new_board_picks_the_tasks_chat_up_and_writes_no_turn_twice(self) -> None:
        first = self.link()
        made = self.made_and_bound(first)
        before = self.stream_turns(made["chat"])
        first.stop()
        first.stop_host()
        self.log.unlink()

        second = self.link()
        self.assertTrue(until(lambda: second.status()["bound"] == 1), second.status())
        self.assertEqual(self.data()["chat"]["session"], made["session"], "bound to the same chat, at the same address")
        self.assertEqual(self.stream_turns(made["chat"]), before, "an idle chat is not loaded for nothing, and nothing is written for it")
        sent = second.dispatch("send", TASK, "second message")  # the person goes on in the task
        self.assertTrue(until(lambda: "session/prompt" in self.sent()), self.sent())
        methods = self.sent()
        self.assertLess(methods.index("session/load"), methods.index("session/prompt"), "the chat is loaded in the new Copilot CLI before the message goes")
        self.assertTrue(until(lambda: [turn["state"] for turn in chatstream.read(self.root, TASK, made["chat"])["turns"]] == ["complete", "complete"]), chatstream.read(self.root, TASK, made["chat"]))
        time.sleep(1.0)  # the looks that would write a replayed turn again have run
        self.assertEqual(self.stream_turns(made["chat"]), before + [sent["turn"]], "the history that came back is the turn the record has: none written twice")

    def test_a_chat_the_page_looks_at_after_a_restart_is_loaded_and_its_history_is_not_written_again(self) -> None:
        """The person's path (T6 of the real run): the board starts again, the task page is opened (the chat is held, so it is loaded and its history comes as actions), then a message."""
        first = self.link()
        made = self.made_and_bound(first)
        self.assertTrue(until(lambda: [turn["state"] for turn in chatstream.read(self.root, TASK, made["chat"])["turns"]] == ["complete"]))
        self.assertEqual(self.written(made["chat"]), {self.stream_turns(made["chat"])[0]: 1})
        first.stop()
        first.stop_host()
        self.log.unlink()

        second = self.link()
        self.assertTrue(until(lambda: second.status()["bound"] == 1), second.status())
        self.in_use(second)  # the chat was used a moment ago: the link holds it
        self.assertTrue(until(lambda: "session/load" in self.sent()), self.sent())
        time.sleep(1.5)  # the history came back as actions
        self.assertEqual(set(self.written(made["chat"]).values()), {1}, "the turn the record holds is not written again when the history comes back")
        sent = second.dispatch("send", TASK, "second message")
        self.assertTrue(until(lambda: [turn["state"] for turn in chatstream.read(self.root, TASK, made["chat"])["turns"]] == ["complete", "complete"]), chatstream.read(self.root, TASK, made["chat"]))
        time.sleep(0.5)
        self.assertEqual(self.written(made["chat"]), {self.stream_turns(made["chat"])[0]: 1, sent["turn"]: 1})

    def test_after_a_restart_the_steps_keep_their_times_their_question_and_the_rounds_numbers(self) -> None:
        """2.0.11: the page showed every step at the time of the load, lost the question, and the round said 0 calls: an empty turn of the same id stood first in the memory."""
        first = self.link()
        made = self.made_and_bound(first)
        chat = made["chat"]
        self.assertTrue(until(lambda: [turn["state"] for turn in chatstream.read(self.root, TASK, chat)["turns"]] == ["complete"]))
        first.stop()
        first.stop_host()
        self.log.unlink()
        turn = self.stream_turns(chat)[0]
        call = {"kind": "toolCall", "toolCall": {"toolCallId": "c1", "toolName": "bash", "status": "completed", "success": True}}
        asked = {"kind": "inputRequest", "request": {"id": "form-0", "message": "QAT too?"}, "response": "accept"}
        kept = [json.loads(line) for line in chatstream.stream_file(self.root, TASK).read_text().splitlines()]
        rows = [row for row in kept if row["k"] == "turn"] + [
            {"k": "part", "chat": chat, "turn": turn, "i": 0, "t": [1000, 2000], "part": call}, {"k": "part", "chat": chat, "turn": turn, "i": 1, "t": [3000, 4000], "part": asked},
            {"k": "part", "chat": chat, "turn": turn, "i": 2, "t": [5000, 0], "part": {"kind": "markdown", "id": "m", "content": "Done."}}] + [row for row in kept if row["k"] == "end"]
        chatstream.stream_file(self.root, TASK).write_text("".join(json.dumps(row) + "\n" for row in rows))

        second = self.link()
        self.assertTrue(until(lambda: second.status()["bound"] == 1), second.status())
        second.receipt(TASK, turn)  # the page asks for the round's numbers before the history is there
        self.in_use(second)

        def steps() -> List[Any]:
            return [(item.get("id"), item.get("t0")) for item in second.turn_items(TASK, turn)["items"]]
        self.assertTrue(until(lambda: "session/load" in self.sent()), self.sent())
        self.assertTrue(until(lambda: steps() == [("c1", 1000), ("q:form-0", 3000), ("m", 5000)]), steps())
        time.sleep(1.5)  # a later look at the chat does not undo it
        self.assertEqual(steps(), [("c1", 1000), ("q:form-0", 3000), ("m", 5000)])
        with second.lock:
            self.assertEqual([one["id"] for one in second.chats[chat]["state"]["turns"]], [turn], "the turn is there once")
        numbers = second.receipt(TASK, turn)
        self.assertEqual((numbers["calls"], isinstance(numbers["ms"], (int, float))), (1, True), numbers)

    def test_a_replayed_turn_the_record_does_not_hold_is_written_once(self) -> None:
        first = self.link()
        made = self.made_and_bound(first)
        self.assertTrue(until(lambda: [turn["state"] for turn in chatstream.read(self.root, TASK, made["chat"])["turns"]] == ["complete"]))
        first.stop()
        first.stop_host()
        self.log.unlink()
        chatstream.stream_file(self.root, TASK).write_text("")  # the record lost its lines

        second = self.link()
        self.assertTrue(until(lambda: second.status()["bound"] == 1), second.status())
        self.in_use(second)
        self.assertTrue(until(lambda: set(self.written(made["chat"]).values()) == {1}, 8), self.written(made["chat"]))
        time.sleep(1.0)
        self.assertEqual(set(self.written(made["chat"]).values()), {1})


class LinkSwitchTests(LinkCase):
    def test_changing_the_way_carries_the_open_tasks_chat_to_the_other_home(self) -> None:
        link = self.link()
        made = self.made_and_bound(link)
        sid = link.own.bridge.sessions[made["session"]].sid
        config.override_path(self.root, "user").write_text(json.dumps({cliway.WAY_KEY: "host"}))
        with mock.patch.object(vslink.agenthost, "Host"):
            link.own_host()
        self.assertIn((sid, "copied"), [(row["id"], row["did"]) for row in link.carried])
        self.assertTrue((self.person / "session-state" / sid).is_dir(), "the session is in the home of the host way")
        self.assertTrue((acpbridge.home_of(self.root) / "session-state" / sid).is_dir(), "and stays in the board's own")


class OwnKeyModelTests(unittest.TestCase):
    """Q2: on the CLI way the harness chooses among the models of the person's own API key; a model that spends Copilot credits runs only when the person picks it."""

    # as the link holds them: `ahp.models_of` over the root state the bridge writes (`_meta.source`)
    MODELS = ahp.models_of({"agents": [{"provider": ahp.LOCAL_PROVIDER, "models": [
        {"id": ident, "name": ident, "policyState": "enabled", "_meta": {"source": "byok" if "/" in ident else "copilot"}}
        for ident in ("claude-haiku-5.5", "claude-sonnet-5.5", "anthropic/claude-sonnet-5-5", "anthropic/claude-haiku-5-5")]}]})

    class Link:
        def __init__(self, models: List[Dict[str, Any]]) -> None:
            self.models = models

        def model_list(self) -> List[Dict[str, Any]]:
            return self.models

        def chat_of(self, task: str) -> Dict[str, Any]:
            return {}

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)

    def test_the_default_of_a_kind_is_a_model_of_the_api_key(self) -> None:
        from modules.task import thinkfacts  # noqa: PLC0415
        link = self.Link(self.MODELS)
        self.assertEqual(thinkfacts.kind_default(self.root, link, {"kind": "qa"}), {"id": "anthropic/claude-haiku-5-5"})
        self.assertEqual((thinkfacts.kind_default(self.root, link, {"kind": "dev"}) or {}).get("id"), "anthropic/claude-sonnet-5-5")

    def test_a_list_with_no_api_key_model_is_chosen_from_as_before(self) -> None:
        from modules.task import thinkfacts  # noqa: PLC0415
        link = self.Link([item for item in self.MODELS if item["source"] == "copilot"])
        self.assertEqual((thinkfacts.kind_default(self.root, link, {"kind": "qa"}) or {}).get("id"), "claude-haiku-5.5")
        self.assertEqual(thinkfacts.own_key_first(link.models), link.models)

    def test_a_pattern_fits_the_name_after_the_provider(self) -> None:
        from modules.task import thinklevel  # noqa: PLC0415
        self.assertTrue(thinklevel.matches("claude-haiku-*", "anthropic/claude-haiku-5-5"))
        self.assertTrue(thinklevel.matches("claude-haiku-*", "claude-haiku-5.5"))
        self.assertFalse(thinklevel.matches("claude-haiku-*", "anthropic/claude-sonnet-5-5"))
        self.assertFalse(thinklevel.matches("claude-haiku-5.5", "anthropic/claude-haiku-5-5"))


if __name__ == "__main__":
    unittest.main()
