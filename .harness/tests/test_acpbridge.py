"""`core/acpbridge.py` (1.10): Copilot CLI made to look like the board's agent host. The board's own `ahp.Connection` talks to the bridge; behind it runs a stand-in for
`copilot --acp` (`data/fake_acp_agent.py`). Each test checks the state the board would hold after the actions it got (`ahp.reduce_chat`, `ahp.reduce_session`)."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import support  # noqa: F401 - HARNESS_COPILOT_CLI=off

from core import acp, acpbridge, ahp

FAKE = Path(__file__).resolve().parent / "data" / "fake_acp_agent.py"
HAIKU = "anthropic/claude-haiku-5-5"


class BridgeCase(unittest.TestCase):
    script: Dict[str, Any] = {}

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="bridge-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        path = self.root / "script.json"
        path.write_text(json.dumps(self.script))
        self.log = self.root / "agent-log.jsonl"
        env = dict(os.environ, FAKE_ACP_SCRIPT=str(path), FAKE_ACP_LOG=str(self.log))
        self.bridge = acpbridge.Bridge(self.root, "copilot", env, argv=[sys.executable, str(FAKE), acp.EXTENSION_FLAG], load_after=0.2)  # as the real command: with the flag that approves the harness extension
        self.bridge.start()
        self.addCleanup(self.bridge.close)
        self.link = self.bridge.connect()
        self.chats: Dict[str, Dict[str, Any]] = {}
        self.sessions: Dict[str, Dict[str, Any]] = {}
        self.roots: List[Dict[str, Any]] = []

    def sent(self) -> List[Dict[str, Any]]:
        """What the board's side made the agent get."""
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines() if line.strip()]

    def pump(self, until: Callable[[], bool], seconds: float = 10.0) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            note = self.link.next_notice(0.1)
            while note is not None:
                self.take(note)
                note = self.link.next_notice(0.0)
            if until():
                return
        self.fail("timed out; chats: " + json.dumps(self.chats)[:1500])

    def take(self, note: Dict[str, Any]) -> None:
        if note.get("method") == "action":
            channel, action = note["params"]["channel"], note["params"]["action"]
            if channel in self.chats:
                ahp.reduce_chat(self.chats[channel], action, keep=10)
            elif channel in self.sessions:
                ahp.reduce_session(self.sessions[channel], action)
        elif str(note.get("method") or "").startswith("root/"):
            self.roots.append(note)

    def new_chat(self, approve: str = "default") -> Dict[str, str]:
        resource = "ahp-session:/" + "board-made-1"
        self.link.call("createSession", {"channel": resource, "provider": ahp.LOCAL_PROVIDER, "workingDirectories": [ahp.folder_uri(self.root)],
                                         "config": {"isolation": "folder", "mode": "interactive", "autoApprove": approve}}, timeout=20)
        state = self.link.subscribe(resource)
        chat = state["defaultChat"]
        self.sessions[resource] = ahp.trimmed_session(state)
        self.chats[chat] = ahp.trimmed(self.link.subscribe(chat))
        return {"session": resource, "chat": chat}

    def send(self, chat: str, text: str, model: Optional[Dict[str, Any]] = None) -> str:
        turn = "turn-" + text[:10].replace(" ", "-")
        message: Dict[str, Any] = {"text": text, "origin": {"kind": "user"}}
        if model:
            message["model"] = model
        self.link.dispatch(chat, {"type": "chat/turnStarted", "turnId": turn, "startedAt": ahp.utc_stamp(), "message": message})
        return turn

    def ended(self, chat: str, count: int = 1) -> Callable[[], bool]:
        return lambda: self.chats[chat].get("activeTurn") is None and len(self.chats[chat].get("turns") or []) >= count


class TurnTests(BridgeCase):
    script = {"turns": {"hello": [{"update": {"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "thinking"}}},
                                  {"update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Hel"}}},
                                  {"update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "lo."}}},
                                  {"update": {"sessionUpdate": "tool_call", "toolCallId": "t1", "title": "ls -la", "kind": "execute", "status": "pending", "rawInput": {"command": "ls -la"}}},
                                  {"update": {"sessionUpdate": "tool_call_update", "toolCallId": "t1", "status": "completed", "content": [{"type": "content", "content": {"type": "text", "text": "a.txt"}}]}},
                                  {"update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Done."}}}, {"stop": "end_turn"}],
                        "slow": [{"update": {"sessionUpdate": "tool_call", "toolCallId": "s1", "title": "sleep 30", "kind": "execute", "status": "pending", "rawInput": {"command": "sleep 30"}}},
                                 {"sleep": 20}, {"stop": "end_turn"}]}}

    def test_a_board_chat_is_made_listed_and_a_turn_comes_back_as_the_hosts_actions(self) -> None:
        made = self.new_chat()
        turn = self.send(made["chat"], "hello", {"id": HAIKU})
        self.pump(self.ended(made["chat"]))
        self.assertIn("root/sessionAdded", [note["method"] for note in self.roots], "the board's session list learns of the new chat")
        done = self.chats[made["chat"]]["turns"][-1]
        self.assertEqual(done["id"], turn)
        self.assertEqual(done["state"], "complete")
        kinds = [part["kind"] for part in done["responseParts"]]
        self.assertEqual(kinds, ["reasoning", "markdown", "toolCall", "markdown"])
        self.assertEqual(done["responseParts"][1]["content"], "Hello.")
        call = done["responseParts"][2]["toolCall"]
        self.assertEqual((call["toolName"], call["status"], call["content"]), ("bash", "completed", [{"type": "text", "text": "a.txt"}]))
        self.assertEqual(json.loads(call["toolInput"]), {"command": "ls -la"})
        sid = self.bridge.sessions[made["session"]].sid
        self.assertEqual(ahp.sdk_ids(self.chats[made["chat"]]), {sid}, "the Copilot id of the chat is on its turn, as the host gives it")
        methods = [item.get("method") for item in self.sent()]
        self.assertIn("session/set_model", methods)
        self.assertEqual([item["params"]["modelId"] for item in self.sent() if item.get("method") == "session/set_model"], [HAIKU])
        items = self.link.sessions()
        self.assertEqual([item["resource"] for item in items], [made["session"]], "a chat the board made keeps the address the board gave it")
        self.assertEqual(ahp.initiator_of(items[0].get("_meta")), "vscode")

    def test_a_stop_cancels_the_turn_and_closes_its_open_tool_call(self) -> None:
        made = self.new_chat()
        turn = self.send(made["chat"], "slow")
        self.pump(lambda: bool((self.chats[made["chat"]].get("activeTurn") or {}).get("responseParts")))
        self.link.dispatch(made["chat"], {"type": "chat/turnCancelled", "turnId": turn, "duration": 1234})
        self.pump(self.ended(made["chat"]))
        done = self.chats[made["chat"]]["turns"][-1]
        self.assertEqual((done["state"], done["duration"]), ("cancelled", 1234))
        self.assertNotEqual(done["responseParts"][0]["toolCall"]["status"], "running")

    def test_a_queued_message_runs_when_the_turn_ends(self) -> None:
        made = self.new_chat()
        self.send(made["chat"], "hello")
        self.link.dispatch(made["chat"], {"type": "chat/pendingMessageSet", "kind": "queued", "id": "q1", "message": {"text": "next one", "origin": {"kind": "user"}}})
        self.pump(self.ended(made["chat"], 2))
        turns = self.chats[made["chat"]]["turns"]
        self.assertEqual(turns[-1]["message"]["text"], "next one")
        self.assertEqual(self.chats[made["chat"]].get("queuedMessages"), [])

    def test_a_steer_goes_to_copilot_at_once_while_the_turn_runs(self) -> None:
        made = self.new_chat()
        self.send(made["chat"], "slow")
        self.pump(lambda: bool((self.chats[made["chat"]].get("activeTurn") or {}).get("responsePart")) or bool((self.chats[made["chat"]].get("activeTurn") or {}).get("responseParts")))
        self.link.dispatch(made["chat"], {"type": "chat/pendingMessageSet", "kind": "steering", "id": "s1", "message": {"text": "hello", "origin": {"kind": "user"}}})
        self.pump(lambda: sum(1 for item in self.sent() if item.get("method") == "session/prompt") >= 2)
        self.assertEqual([item["params"]["prompt"][0]["text"] for item in self.sent() if item.get("method") == "session/prompt"], ["slow", "hello"])
        self.assertEqual(ahp.steering(self.chats[made["chat"]]), [], "the steer was taken")


class AskTests(BridgeCase):
    script = {"turns": {
        "risky": [{"update": {"sessionUpdate": "tool_call", "toolCallId": "c1", "title": "curl -sI https://example.com", "kind": "execute", "status": "pending", "rawInput": {"command": "curl -sI https://example.com"}}},
                  {"ask": "session/request_permission", "params": {"toolCall": {"toolCallId": "c1", "title": "bash: The user must confirm this terminal command: it goes on the network.", "kind": "execute", "rawInput": {"command": "curl -sI https://example.com"}},
                                                                     "options": [{"optionId": "allow_once", "kind": "allow_once", "name": "Allow once"}, {"optionId": "allow_always", "kind": "allow_always", "name": "Always"}, {"optionId": "reject_once", "kind": "reject_once", "name": "Deny"}]}},
                  {"stop": "end_turn"}],
        "question": [{"ask": "elicitation/create", "params": {"mode": "form", "message": "Pick a color.", "requestedSchema": {"type": "object", "properties": {"color": {"type": "string", "title": "Color", "oneOf": [{"const": "red", "title": "Red"}, {"const": "blue", "title": "Blue"}]}}, "required": ["color"]}}},
                     {"stop": "end_turn"}],
        "extension": [{"ask": "session/request_permission", "params": {"toolCall": {"toolCallId": "extension-launch-1", "title": "Launch extension \"project:harness\"?", "kind": "other", "rawInput": {"extensionName": "project:harness"}},
                                                                         "options": [{"optionId": "allow_once", "kind": "allow_once"}, {"optionId": "reject_once", "kind": "reject_once"}]}}, {"stop": "end_turn"}],
        "other extension": [{"ask": "session/request_permission", "params": {"toolCall": {"toolCallId": "extension-launch-2", "title": "Launch extension \"user:other\"?", "kind": "other", "rawInput": {"extensionName": "user:other"}},
                                                                         "options": [{"optionId": "allow_once", "kind": "allow_once"}, {"optionId": "reject_once", "kind": "reject_once"}]}}, {"stop": "end_turn"}]}}

    def waiting(self, session: str) -> List[Dict[str, Any]]:
        return self.sessions[session].get("inputNeeded") or []

    def answered(self) -> List[Dict[str, Any]]:
        """The answers the bridge sent back to the agent's own requests."""
        return [item for item in self.sent() if "method" not in item and "result" in item]

    def test_a_held_call_is_a_card_and_the_persons_no_goes_back_as_reject_once(self) -> None:
        made = self.new_chat()
        self.send(made["chat"], "risky")
        self.pump(lambda: bool(self.waiting(made["session"])))
        item = self.waiting(made["session"])[0]
        self.assertEqual(item["kind"], "toolConfirmation")
        self.assertEqual(item["toolCall"]["status"], "pending-confirmation")
        self.assertIn("goes on the network", item["toolCall"]["confirmationTitle"])
        from modules.task import chatask  # noqa: PLC0415
        view = chatask.shown(item)
        self.assertEqual(view["kind"], "confirm")
        self.link.dispatch(made["chat"], chatask.confirm_action(item, False))
        self.pump(self.ended(made["chat"]))
        answers = self.answered()
        self.assertEqual(answers[-1]["result"]["outcome"]["optionId"], "reject_once")
        self.assertEqual(self.waiting(made["session"]), [])

    def test_a_yes_is_allow_once_never_allow_always(self) -> None:
        made = self.new_chat()
        self.send(made["chat"], "risky")
        self.pump(lambda: bool(self.waiting(made["session"])))
        from modules.task import chatask  # noqa: PLC0415
        self.link.dispatch(made["chat"], chatask.confirm_action(self.waiting(made["session"])[0], True))
        self.pump(self.ended(made["chat"]))
        self.assertEqual(self.answered()[-1]["result"]["outcome"]["optionId"], "allow_once")

    def test_a_form_question_is_answered_from_the_board(self) -> None:
        made = self.new_chat()
        self.send(made["chat"], "question")
        self.pump(lambda: bool(self.waiting(made["session"])))
        item = self.waiting(made["session"])[0]
        from modules.task import chatask  # noqa: PLC0415
        view = chatask.shown(item)
        self.assertEqual((view["kind"], view["supported"]), ("question", True))
        self.assertEqual([option["id"] for option in view["questions"][0]["options"]], ["red", "blue"])
        actions, _line = chatask.answer_actions(item, {"color": "blue"})
        for action in actions:
            self.link.dispatch(made["chat"], action)
        self.pump(self.ended(made["chat"]))
        self.assertEqual(self.answered()[-1]["result"], {"action": "accept", "content": {"color": "blue"}})
        from modules.task import chatlive  # noqa: PLC0415
        part = next(part for part in self.chats[made["chat"]]["turns"][-1]["responseParts"] if part.get("kind") == "inputRequest")
        shown = chatlive.ask_item(part, "q")
        self.assertEqual((shown["st"], [one["answer"] for one in shown["qs"]]), ("done", ["Blue"]), "the answered question is drawn as answered, with the answer")

    def test_once_everything_is_answered_the_session_says_it_runs_again(self) -> None:
        """It went on saying "input": the page stood at "Sent. Waiting for the agent to start" for two minutes and did not show the next card."""
        from modules.task import chatask  # noqa: PLC0415

        for text in ("question", "risky"):
            made = self.new_chat()
            one, said = self.bridge.sessions[made["session"]], []
            real = self.bridge._status
            with mock.patch.object(self.bridge, "_status", side_effect=lambda session, bits: (said.append(bits), real(session, bits))):
                self.send(made["chat"], text)
                self.pump(lambda: bool(self.waiting(made["session"])))
                self.assertEqual(one.status, ahp.IN_PROGRESS | ahp.INPUT_NEEDED)
                item = self.waiting(made["session"])[0]
                for action in (chatask.answer_actions(item, {"color": "blue"})[0] if text == "question" else [chatask.confirm_action(item, True)]):
                    self.link.dispatch(made["chat"], action)
                self.pump(self.ended(made["chat"]))
            self.assertEqual(said, [ahp.IN_PROGRESS, ahp.IN_PROGRESS | ahp.INPUT_NEEDED, ahp.IN_PROGRESS, ahp.IDLE], text)

    def test_the_harness_extension_that_asks_to_launch_is_allowed_once_and_never_shown(self) -> None:
        made = self.new_chat()
        self.send(made["chat"], "extension")
        self.pump(self.ended(made["chat"]))
        self.assertEqual(self.waiting(made["session"]), [])
        self.assertEqual(self.answered()[-1]["result"]["outcome"]["optionId"], "allow_once")
        self.assertFalse(self.bridge.sessions[made["session"]].unguarded)
        self.assertEqual((self.bridge.ext_allowed, self.bridge.ext_refused), (1, 0))

    def test_with_the_flag_taken_out_of_the_command_the_harness_extension_is_refused_and_the_board_sends_no_more(self) -> None:
        """GOAL item 5: no message without the extension. One switch removed: the launch request is refused, the chat is unguarded, and `ready` says so (the board then makes and sends nothing)."""
        from modules.task import ready  # noqa: PLC0415

        self.bridge.argv = [item for item in self.bridge.argv if item != acp.EXTENSION_FLAG]
        made = self.new_chat()
        self.send(made["chat"], "extension")
        self.pump(self.ended(made["chat"]))
        self.assertEqual(self.answered()[-1]["result"]["outcome"]["optionId"], "reject_once")
        self.assertTrue(self.bridge.sessions[made["session"]].unguarded)
        self.assertEqual((self.bridge.ext_allowed, self.bridge.ext_refused), (0, 1))
        self.assertEqual(ready.RED_FIX["cli-unguarded"], "restart")  # the board's red line for it (`test_vslink_cli`: `unguarded: 1` is `fail`, `cli-unguarded`)

    def test_another_extension_that_asks_to_launch_is_refused_and_never_shown(self) -> None:
        made = self.new_chat()
        self.send(made["chat"], "other extension")
        self.pump(self.ended(made["chat"]))
        self.assertEqual(self.waiting(made["session"]), [])
        self.assertEqual(self.answered()[-1]["result"]["outcome"]["optionId"], "reject_once")
        self.assertTrue(self.bridge.sessions[made["session"]].unguarded)
        self.assertEqual(self.bridge.ext_refused, 1)


class ModelTests(BridgeCase):
    def test_models_say_their_source_and_an_api_key_model_has_no_thinking_effort(self) -> None:
        self.new_chat()
        state = self.link.subscribe(ahp.ROOT_CHANNEL)
        models = {model["id"]: model for model in ahp.models_of(state)}
        self.assertIsNone(models[HAIKU]["thinking"])
        self.assertEqual(models["claude-sonnet-5.5"]["thinking"]["levels"], list(acpbridge.EFFORTS))
        self.assertTrue(ahp.declare_trust(self.link, self.root), "the board's trust check passes: Copilot CLI's own trust list is written instead")
        self.assertTrue(ahp.declare_extension(self.link))
        config = json.loads((acpbridge.home_of(self.root) / "config.json").read_text())
        self.assertIn(str(self.root), config["trustedFolders"])

    def test_auto_approve_is_allow_all_on_and_default_is_left_off(self) -> None:
        self.new_chat("autoApprove")
        options = [item["params"] for item in self.sent() if item.get("method") == "session/set_config_option"]
        self.assertEqual(options, [{"sessionId": options[0]["sessionId"], "configId": "allow_all", "value": "on"}])


class LoadTests(BridgeCase):
    script = {"loadable": ["old-session-1"], "replay": [
        {"sessionUpdate": "user_message_chunk", "content": {"type": "text", "text": "first question"}},
        {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "first answer"}},
        {"sessionUpdate": "user_message_chunk", "content": {"type": "text", "text": "second question"}},
        {"sessionUpdate": "tool_call", "toolCallId": "r1", "title": "README.md", "kind": "read", "status": "completed", "rawInput": {"path": "README.md"}},
        {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "second answer"}}]}

    def test_a_chat_the_board_holds_is_loaded_and_its_history_comes_as_turns(self) -> None:
        one = self.bridge._adopt("old-session-1", str(self.root), "An old chat")
        snapshot = self.link.subscribe(one.chat)
        self.chats[one.chat] = ahp.trimmed(snapshot)
        self.assertEqual(ahp.sdk_ids(snapshot), {"old-session-1"}, "before its history loads, the chat names its Copilot id")
        self.pump(lambda: any((turn.get("message") or {}).get("text") == "second question" for turn in self.chats[one.chat].get("turns") or []))
        last = self.chats[one.chat]["turns"][-1]
        self.assertEqual([part["kind"] for part in last["responseParts"]], ["toolCall", "markdown"])
        self.assertEqual(last["responseParts"][1]["content"], "second answer")
        self.assertIn("session/load", [item.get("method") for item in self.sent()])

    def test_a_chat_read_once_is_not_loaded(self) -> None:
        one = self.bridge._adopt("old-session-1", str(self.root), "An old chat")
        self.link.subscribe(one.chat)
        self.link.unsubscribe(one.chat)
        time.sleep(0.5)
        self.assertNotIn("session/load", [item.get("method") for item in self.sent()])


class DeadTests(BridgeCase):
    def test_copilot_that_ends_closes_the_connection(self) -> None:
        made = self.new_chat()
        self.send(made["chat"], "die")
        end = time.monotonic() + 10
        while time.monotonic() < end and not self.link.closed:
            try:
                self.link.next_notice(0.2)
            except ahp.ConnectionClosed:
                break
        self.assertFalse(self.bridge.alive())


REAL = json.loads((Path(__file__).resolve().parent / "data" / "acp_real_turns.json").read_text())


def recorded(name: str) -> List[Dict[str, Any]]:
    """A turn as Copilot CLI 1.0.121 sent it (spike record, paths replaced): the stand-in sends the same updates and asks, without its own echo."""
    return [dict(step, echo=False) if "ask" in step else step for step in REAL[name]["steps"]]


class RealTurnTests(BridgeCase):
    script = {"turns": {REAL["subagent"]["prompt"]: recorded("subagent"), REAL["held"]["prompt"]: recorded("held"), "sub held": [
        *[step for step in recorded("subagent") if (step.get("update") or {}).get("toolCallId") == "toolu_014kHEzskD4WM4N7DoBiyMYW" and step["update"]["sessionUpdate"] == "tool_call"],
        {"update": {"sessionUpdate": "tool_call", "toolCallId": "inner-1", "title": "curl -sI https://example.com", "kind": "execute", "status": "pending", "rawInput": {"command": "curl -sI https://example.com"},
                    "_meta": {"github.com/copilot": {"agentId": "0bb061d9-9644-4f89-9fb9-c6bd067eff18"}}}},
        {"ask": "session/request_permission", "echo": False, "params": {"toolCall": {"toolCallId": "inner-1", "title": "bash: The user must confirm this terminal command: it goes on the network.", "kind": "execute"},
                                                                        "options": [{"optionId": "allow_once", "kind": "allow_once"}, {"optionId": "reject_once", "kind": "reject_once"}]}},
        {"update": {"sessionUpdate": "tool_call_update", "toolCallId": "toolu_014kHEzskD4WM4N7DoBiyMYW", "status": "completed", "content": [{"type": "content", "content": {"type": "text", "text": "done"}}]}},
        {"stop": "end_turn"}]}}

    def test_a_subagents_words_and_calls_go_to_its_own_chat_and_its_result_to_the_main_one(self) -> None:
        made = self.new_chat()
        self.send(made["chat"], REAL["subagent"]["prompt"])
        self.pump(self.ended(made["chat"]))
        done = self.chats[made["chat"]]["turns"][-1]
        self.assertEqual(done["state"], "complete")
        calls = [part["toolCall"] for part in done["responseParts"] if part["kind"] == "toolCall"]
        self.assertEqual([(call["toolName"], call["status"]) for call in calls], [("task", "completed")], "the subagent's own file read is not in the main chat")
        sub = calls[0]["_meta"]["subagentChatUri"]
        self.assertEqual(done["responseParts"][-1]["content"], "# Plain test folder")
        listed = [item["chat"] for item in self.sessions[made["session"]].get("subchats") or []]
        self.assertIn(sub, listed, "the session lists the subagent's chat, as the host does")
        inner = self.link.subscribe(sub)
        words = [part for turn in inner.get("turns") or [] for part in turn.get("responseParts") or []]
        self.assertIn("view", [part["toolCall"]["toolName"] for part in words if part["kind"] == "toolCall"])
        self.assertIn("# Plain test folder", " ".join(part.get("content", "") for part in words if part["kind"] == "markdown"))
        self.assertEqual(inner["turns"][-1]["state"], "complete")
        self.assertEqual(" ".join(part.get("content", "") for part in words if part["kind"] == "markdown").count("# Plain test folder"), 1, "its result is not said twice")
        self.assertEqual((self.bridge.sessions[made["session"]].size, self.bridge.sessions[made["session"]].compactions), (100000, 0),
                         "the subagent's own context size is not the main chat's, nor a compaction of it")

    def test_a_held_call_inside_a_subagent_is_answered_from_the_subagents_chat(self) -> None:
        made = self.new_chat()
        self.send(made["chat"], "sub held")
        self.pump(lambda: bool(self.sessions[made["session"]].get("inputNeeded")))
        item = self.sessions[made["session"]]["inputNeeded"][0]
        self.assertTrue(item["chat"].startswith(made["chat"] + "/sub/"), "the card names the subagent's chat, as the host does")
        from modules.task import chatask  # noqa: PLC0415
        self.link.dispatch(item["chat"], chatask.confirm_action(item, True))  # where vslink sends it (`item["chat"]`)
        self.pump(self.ended(made["chat"]))
        answers = [entry for entry in self.sent() if "method" not in entry and "result" in entry]
        self.assertEqual(answers[-1]["result"]["outcome"]["optionId"], "allow_once")

    def test_a_held_command_waits_for_the_person_and_a_no_fails_the_call(self) -> None:
        made = self.new_chat()
        self.send(made["chat"], REAL["held"]["prompt"])
        self.pump(lambda: bool(self.sessions[made["session"]].get("inputNeeded")))
        item = self.sessions[made["session"]]["inputNeeded"][0]
        self.assertIn("curl -sI https://example.com", item["toolCall"]["toolInput"])
        from modules.task import chatask  # noqa: PLC0415
        self.link.dispatch(made["chat"], chatask.confirm_action(item, False))
        self.pump(self.ended(made["chat"]))
        done = self.chats[made["chat"]]["turns"][-1]
        call = next(part["toolCall"] for part in done["responseParts"] if part["kind"] == "toolCall")
        self.assertEqual(call["status"], "cancelled", "a call the person said no to ends as the host ends it")
        self.assertEqual(done["state"], "complete")
        self.assertEqual([part["kind"] for part in done["responseParts"]][-1], "markdown")


class FormTests(unittest.TestCase):
    def test_questions_of_every_kind(self) -> None:
        found = acpbridge.questions_of({"properties": {"a": {"type": "string", "enum": ["x", "y"]}, "b": {"type": "boolean", "title": "OK?"}, "c": {"type": "integer"},
                                                       "d": {"type": "array", "items": {"anyOf": [{"const": "p", "title": "P"}]}}, "e": {"type": "string", "description": "free"}}, "required": ["b"]})
        self.assertEqual([(item["id"], item["kind"], item["required"]) for item in found],
                         [("a", "single-select", False), ("b", "boolean", True), ("c", "integer", False), ("d", "multi-select", False), ("e", "text", False)])

    def test_form_content_takes_only_submitted_answers(self) -> None:
        questions = acpbridge.questions_of({"properties": {"a": {"enum": ["x"]}, "b": {"type": "string"}}})
        content = acpbridge.form_content({"a": {"state": "submitted", "value": {"kind": "selected", "value": "x"}}, "b": {"state": "skipped"}}, questions)
        self.assertEqual(content, {"a": "x"})


if __name__ == "__main__":
    unittest.main()
