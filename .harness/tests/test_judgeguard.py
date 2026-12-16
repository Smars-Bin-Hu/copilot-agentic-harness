"""The guard of the board's own chats (hook extension, stage 2): `judgeguard` (pure decisions) and what `vslink` does with them against a fake host."""

from __future__ import annotations

import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

import support  # noqa: F401 - HARNESS_VSCODE_CLI=off
from taskcase import SESSION, TASK
from test_vslink import LinkCase, chat_state, until

from core import ahp, messages, tasks
from core.state import atomic_write
from modules.task import judgeguard, vslink

NOW = 1_800_000_000.0
STARTED = datetime.fromtimestamp(NOW - 5, timezone.utc).isoformat().replace("+00:00", "Z")


def call(ident: str, tool: str = "bash", command: str = "mkdir x", status: str = "pending-confirmation") -> Dict[str, Any]:
    return {"kind": "toolCall", "toolCall": {"toolCallId": ident, "toolName": tool, "status": status, "toolInput": '{"command": "%s"}' % command,
                                              "options": [{"id": "allow-once", "kind": "approve"}, {"id": "skip", "kind": "deny"}]}}


def load_question(ident: str, extension: str = "harness", scope: str = "project") -> Dict[str, Any]:
    """The host's load question for an extension, as the lab copy showed it (test/consent-shape.md of the goal)."""
    part = call(ident, judgeguard.CONSENT_TOOL)
    part["toolCall"]["invocationMessage"] = "Extension '%s' (%s:%s) wants to load with these permissions: register hooks." % (extension, scope, extension)
    part["toolCall"]["options"] = [{"id": "allow-once", "kind": "approve"}, {"id": "allow-extension-always", "kind": "approve"}, {"id": "not-now", "kind": "deny"}, {"id": "deny-extension-always", "kind": "deny"}]
    return part


def skill_note(name: str = "harness-my-task", ident: str = "synth-skill-36c61343-e972-4678-8f28-d1a0bbfbf3e1") -> Dict[str, Any]:
    """The host's synthetic call for a message that starts with `/skill`, as a real record shows it (a lab copy's stream.jsonl, host 1.147): completed at once, nothing run."""
    markdown = "Read skill [%s](file:///x/.github/skills/%s/SKILL.md)" % (name, name)
    return {"kind": "toolCall", "toolCall": {"status": "completed", "toolCallId": ident, "toolName": "skill", "displayName": "Read Skill", "invocationMessage": {"markdown": markdown},
                                              "toolInput": '{"skill":"%s"}' % name, "confirmed": "not-needed", "success": True, "pastTenseMessage": {"markdown": markdown}}}


def chat(parts: List[Dict[str, Any]], started: str = STARTED, approve: Any = None) -> Dict[str, Any]:
    state: Dict[str, Any] = chat_state(SESSION)  # one finished turn that names the Copilot session: it is what binds the chat to the task
    state["activeTurn"] = {"id": "t9", "startedAt": started, "responseParts": parts}
    if approve is not None:
        state["config"] = {"values": {"autoApprove": approve}}
    return state


CONNECTED = {"state": "connected", "since": NOW - 100}
NEVER = {"state": "never"}


def kinds(acts: List[Dict[str, Any]]) -> List[str]:
    return [act["do"] for act in acts]


class LookTests(unittest.TestCase):
    def test_the_load_question_of_the_extension_is_answered_allow_always(self) -> None:
        acts = judgeguard.look(chat([load_question("c1")]), CONNECTED, NOW)
        self.assertEqual(kinds(acts), ["consent"])
        self.assertEqual(acts[0]["action"], {"type": "chat/toolCallConfirmed", "turnId": "t9", "toolCallId": "c1", "approved": True, "selectedOptionId": "allow-extension-always"})

    def test_a_load_question_with_no_always_choice_is_answered_allow_once(self) -> None:
        question = load_question("c1")
        question["toolCall"]["options"] = [{"id": "allow-once", "kind": "approve"}, {"id": "not-now", "kind": "deny"}]
        acts = judgeguard.look(chat([question]), CONNECTED, NOW)
        self.assertEqual(acts[0]["action"]["selectedOptionId"], "allow-once")

    def test_a_call_that_waits_for_copilot_is_denied_and_the_turn_is_stopped_as_unjudged(self) -> None:
        acts = judgeguard.look(chat([call("c1", command="rm -rf build")]), CONNECTED, NOW)
        self.assertEqual(kinds(acts), ["deny", "cancel"])
        self.assertEqual((acts[0]["action"]["type"], acts[0]["action"]["approved"], acts[0]["action"]["selectedOptionId"]), ("chat/toolCallConfirmed", False, "skip"))
        self.assertEqual((acts[1]["why"], acts[1]["turn"], acts[1]["command"]), ("unjudged", "t9", "rm -rf build"))

    def test_a_call_the_gate_answered_with_ask_is_left_to_the_person(self) -> None:
        """The gate's own question (`ask`) makes Copilot ask the person: that confirmation was judged, so it is neither denied nor a reason to stop; another call that waits still is."""
        asked = lambda ident: ident == "c1"  # noqa: E731
        self.assertEqual(judgeguard.look(chat([call("c1")]), CONNECTED, NOW, asked=asked), [])
        acts = judgeguard.look(chat([call("c1"), call("c2", command="rm x")]), CONNECTED, NOW, asked=asked)
        self.assertEqual([(act["do"], act.get("call", act.get("why"))) for act in acts], [("deny", "c2"), ("cancel", "unjudged")])

    def test_an_ask_lookup_that_fails_counts_as_not_judged(self) -> None:
        def broken(ident: str) -> bool:
            raise RuntimeError("gone")
        self.assertEqual(kinds(judgeguard.look(chat([call("c1")]), CONNECTED, NOW, asked=broken)), ["deny", "cancel"])
        self.assertEqual(kinds(judgeguard.look(chat([call("c1")]), CONNECTED, NOW, asked=lambda ident: "yes")), ["deny", "cancel"])  # only a plain True counts

    def test_only_the_harness_extension_of_this_repository_is_let_in(self) -> None:
        """Review A: any other extension (another name, or a `harness` that is not the project's) gets "not now", never a setting that stays; it is no reason to stop the turn."""
        for part in (load_question("c1", "helper"), load_question("c1", "harness", "user"), call("c1", judgeguard.CONSENT_TOOL)):
            acts = judgeguard.look(chat([part]), CONNECTED, NOW)
            self.assertEqual(kinds(acts), ["consent"], part)
            self.assertEqual(acts[0]["action"], {"type": "chat/toolCallConfirmed", "turnId": "t9", "toolCallId": "c1", "approved": False, "selectedOptionId": "not-now"})

    def test_the_consent_is_answered_before_a_denial_and_a_running_call_is_left_alone(self) -> None:
        acts = judgeguard.look(chat([call("c0", status="running"), load_question("c1"), call("c2")]), CONNECTED, NOW)
        self.assertEqual(kinds(acts), ["consent", "deny", "cancel"])

    def test_an_extension_that_went_away_during_the_turn_stops_it_as_lost_at_once(self) -> None:
        """Once a tool call came (chat-reclaim: before one, a host refresh may be starting a new extension: test_chatreclaim.RefreshTests)."""
        gone = {"state": "gone", "since": NOW - 1, "why": "timeout"}
        acts = judgeguard.look(chat([call("c0", status="completed")]), gone, NOW)
        self.assertEqual([(act["do"], act["why"], act["reason"]) for act in acts], [("cancel", "lost", "timeout")])

    def test_an_extension_that_went_before_the_turn_is_given_ARM_S_to_come_back(self) -> None:
        old = {"state": "gone", "since": NOW - 1000, "why": "end"}
        running = [call("c1", status="running")]
        self.assertEqual(judgeguard.look(chat(running), old, NOW), [])  # 5 s into the turn
        late = datetime.fromtimestamp(NOW - judgeguard.ARM_S - 1, timezone.utc).isoformat()
        self.assertEqual([(act["do"], act["why"]) for act in judgeguard.look(chat(running, late), old, NOW)], [("cancel", "nostart")])

    def test_an_extension_that_never_connected_stops_the_turn_only_after_ARM_S_and_only_once_a_tool_call_came(self) -> None:
        running = [call("c1", status="running")]
        self.assertEqual(judgeguard.look(chat(running), NEVER, NOW), [])
        self.assertEqual(judgeguard.look(chat(running), NEVER, NOW, turn_started=NOW - judgeguard.ARM_S + 1), [])
        acts = judgeguard.look(chat(running), NEVER, NOW, turn_started=NOW - judgeguard.ARM_S - 1)
        self.assertEqual([(act["do"], act["why"], act["reason"]) for act in acts], [("cancel", "nostart", "never")])
        self.assertEqual(judgeguard.look(chat([{"kind": "markdown", "content": "An answer"}]), NEVER, NOW, turn_started=NOW - judgeguard.ARM_S - 600), [])  # a turn that only writes text ran nothing unjudged

    def test_the_host_s_synthetic_skill_call_is_no_tool_call_so_a_slash_message_is_not_stopped_as_nostart(self) -> None:
        """1.9.2 (hotfix), work PC 2026-12-03: `/harness-my-task ...` made the host note a "skill" call at once; ARM_S had run out while the host prepared the new session, and the turn was stopped
        0.1 s after its extension connected. The note ran nothing, so it counts as nothing."""
        late = NOW - judgeguard.ARM_S - 60  # past ARM_S, within SILENT_S (1.9.8: a turn that shows nothing for longer is stuck)
        only = chat([skill_note()])
        self.assertFalse(judgeguard.called(only))
        self.assertEqual(judgeguard.look(only, NEVER, NOW, turn_started=late), [])
        self.assertEqual(judgeguard.look(only, {"state": "unknown"}, NOW, turn_started=late), [])
        gone = {"state": "gone", "since": NOW - 10, "why": "end"}  # it went 10 s ago, in this turn: a real call would stop the turn at once, the note leaves ARM_S for a new extension
        self.assertEqual(judgeguard.look(chat([skill_note()]), gone, NOW, turn_started=NOW - 300), [])
        self.assertEqual([act["why"] for act in judgeguard.look(chat([skill_note(), call("c1", status="running")]), gone, NOW, turn_started=NOW - 300)], ["lost"])

    def test_a_real_call_after_the_synthetic_skill_call_stops_the_turn_as_before(self) -> None:
        late = NOW - judgeguard.ARM_S - 600
        both = chat([skill_note(), call("c1", status="running")])
        self.assertTrue(judgeguard.called(both))
        self.assertEqual([(act["do"], act["why"]) for act in judgeguard.look(both, NEVER, NOW, turn_started=late)], [("cancel", "nostart")])
        # only the host's own note is left out: a "skill" call with an id the host did not make, or a note id under another tool name, is a call
        own = chat([skill_note(ident="call_abc")])
        self.assertTrue(judgeguard.called(own))
        self.assertTrue(judgeguard.called(chat([call("synth-skill-1", status="running")])))
        self.assertEqual([(act["do"], act["why"]) for act in judgeguard.look(own, NEVER, NOW, turn_started=late)], [("cancel", "nostart")])

    def test_the_load_question_still_blocks_the_count_after_the_synthetic_skill_call(self) -> None:
        late = NOW - judgeguard.ARM_S - 600
        asking = chat([skill_note(), load_question("c1")])
        self.assertEqual(kinds(judgeguard.look(asking, NEVER, NOW, turn_started=late)), ["consent"])
        loading = chat([skill_note(), load_question("c1"), call("c2", status="running")])
        loading["activeTurn"]["responseParts"][1]["toolCall"]["status"] = "running"
        self.assertEqual(judgeguard.look(loading, NEVER, NOW, turn_started=late), [])

    def test_no_turn_is_stopped_while_the_extension_s_load_question_waits_or_the_extension_loads(self) -> None:
        late = NOW - judgeguard.ARM_S - 60  # the work PC, 2026-12-01: the question came 41 s after the message, and the board stopped the turn as it answered it
        waiting = chat([load_question("c1")])
        acts = judgeguard.look(waiting, NEVER, NOW, turn_started=late)
        self.assertEqual(kinds(acts), ["consent"])
        loading = chat([load_question("c1")])
        loading["activeTurn"]["responseParts"][0]["toolCall"]["status"] = "running"
        self.assertEqual(judgeguard.look(loading, NEVER, NOW, turn_started=late), [])
        loaded = chat([load_question("c1"), call("c2", status="running")])
        loaded["activeTurn"]["responseParts"][0]["toolCall"]["status"] = "completed"
        self.assertEqual([(act["do"], act["why"]) for act in judgeguard.look(loaded, NEVER, NOW, turn_started=late)], [("cancel", "nostart")])
        self.assertEqual(judgeguard.look(loaded, NEVER, NOW, turn_started=NOW - 5), [])  # the board answered 5 s ago: ARM_S counts from then

    def test_a_session_still_being_prepared_is_never_stopped_as_nostart(self) -> None:
        """1.9.3: a new chat on a slow PC is prepared 35 to 45 s after its turn began (spike a1: the snapshot says `lifecycle: creating` until `session/ready`): no extension can have started."""
        running = chat([call("c1", status="running")])
        late = NOW - 45
        self.assertEqual(judgeguard.look(running, NEVER, NOW, turn_started=late, preparing=True), [])
        self.assertEqual(judgeguard.look(running, {"state": "unknown"}, NOW, turn_started=late, preparing=True), [])
        self.assertEqual([(act["do"], act["why"]) for act in judgeguard.look(running, NEVER, NOW, turn_started=late)], [("cancel", "nostart")])  # an old chat (no creating phase): as before
        waiting = chat([call("c1")])
        self.assertEqual(kinds(judgeguard.look(waiting, NEVER, NOW, turn_started=late, preparing=True)), ["deny", "cancel"])  # a call nobody judged is still not run (stopped as unjudged)

    def test_a_turn_that_shows_nothing_for_SILENT_S_with_no_extension_is_stopped(self) -> None:
        """1.9.8: on a fresh agent host the extension waited for a load answer the host never showed; the turn showed nothing and never ended (Mac, 2026-12-05)."""
        late = NOW - judgeguard.SILENT_S - 1
        for presence in ({"state": "unknown"}, NEVER):
            acts = judgeguard.look(chat([]), presence, NOW, turn_started=late)
            self.assertEqual([(act["do"], act["why"], act["reason"]) for act in acts], [("cancel", "nostart", "silent")])
        self.assertEqual(judgeguard.look(chat([]), CONNECTED, NOW, turn_started=late), [])  # an extension is there: a long model call is not stuck
        self.assertEqual(judgeguard.look(chat([]), NEVER, NOW, turn_started=NOW - judgeguard.SILENT_S + 5), [])  # within the limit
        self.assertEqual(judgeguard.look(chat([]), NEVER, NOW, turn_started=late, preparing=True), [])  # the host still prepares the session
        self.assertEqual([act["why"] for act in judgeguard.look(chat([skill_note()]), NEVER, NOW, turn_started=late)], ["nostart"])  # the host's own note of a `/skill` message is not a sign of life
        text = chat([{"kind": "markdown", "content": "Thinking about it"}])
        self.assertEqual(judgeguard.look(text, {"state": "unknown"}, NOW, turn_started=late), [])  # something came: the turn moves

    def test_while_the_chat_s_copilot_session_id_is_unknown_the_turn_is_stopped_only_once_a_tool_call_came(self) -> None:
        unknown = {"state": "unknown"}
        late = NOW - judgeguard.ARM_S - 60
        self.assertEqual(judgeguard.look(chat([]), unknown, NOW, turn_started=late), [])  # a long first model call: nothing could run, nothing to stop
        acts = judgeguard.look(chat([call("c1", status="running")]), unknown, NOW, turn_started=late)
        self.assertEqual([(act["do"], act["why"], act["reason"]) for act in acts], [("cancel", "nostart", "unknown")])
        self.assertEqual(kinds(judgeguard.look(chat([load_question("c1")]), unknown, NOW, turn_started=late)), ["consent"])  # the load question is not a tool call of the agent
        self.assertEqual(judgeguard.look(chat([call("c1", status="running")]), unknown, NOW, turn_started=NOW - 5), [])  # within ARM_S

    def test_a_connected_extension_and_no_waiting_call_means_nothing_to_do_and_an_idle_chat_nothing_either(self) -> None:
        self.assertEqual(judgeguard.look(chat([call("c1", status="running")]), CONNECTED, NOW), [])
        self.assertEqual(judgeguard.look({"turns": [], "activeTurn": None}, NEVER, NOW), [])

    def test_a_subagent_chat_only_has_its_calls_looked_at(self) -> None:
        acts = judgeguard.look(chat([call("s1")]), NEVER, NOW, turn_started=NOW - 999, main=False)
        self.assertEqual(kinds(acts), ["deny"])

    def test_a_chat_on_allow_all_is_put_back_to_the_default_and_the_default_or_unknown_is_left(self) -> None:
        self.assertEqual(judgeguard.look({"turns": [], "activeTurn": None}, NEVER, NOW, approve="autoApprove"), [{"do": "reset", "value": "default", "was": "autoApprove"}])
        self.assertEqual(kinds(judgeguard.look({"turns": []}, NEVER, NOW, approve="assisted")), ["reset"])
        self.assertEqual(judgeguard.look({"turns": []}, NEVER, NOW, approve="default"), [])
        self.assertEqual(judgeguard.look({"turns": []}, NEVER, NOW, approve=None), [])

    def test_with_assisted_on_a_chat_is_on_assisted_only_while_its_extension_is_there(self) -> None:
        """1.9.43: without the extension no hook judges a call, and Copilot's model alone would run what it approves: the chat goes back to the default at once."""
        self.assertEqual(judgeguard.look({"turns": []}, CONNECTED, NOW, approve="default", assisted=True), [{"do": "reset", "value": "assisted", "was": "default"}])
        self.assertEqual(judgeguard.look({"turns": []}, CONNECTED, NOW, approve="assisted", assisted=True), [])
        for presence in (NEVER, {"state": "gone", "since": NOW - 5, "why": "end"}, {"state": "unknown"}):
            self.assertEqual(judgeguard.look({"turns": []}, presence, NOW, approve="assisted", assisted=True), [{"do": "reset", "value": "default", "was": "assisted"}], presence)
        self.assertEqual(kinds(judgeguard.look({"turns": []}, CONNECTED, NOW, approve="autoApprove", assisted=True)), ["reset"])
        self.assertEqual(kinds(judgeguard.look({"turns": []}, CONNECTED, NOW, approve="assisted", assisted=False)), ["reset"], "switched off: back to the default")

    def test_a_call_the_harness_left_to_copilot_waits_for_the_person(self) -> None:
        """1.9.43: the service notes a call it answered with harnessLeave as it notes an ask: Copilot's confirmation of it is for the person, not a call nobody judged."""
        acts = judgeguard.look(chat([call("c1")]), CONNECTED, NOW, turn_started=NOW - 5, approve="assisted", asked=lambda ident: ident == "c1", assisted=True)
        self.assertEqual(acts, [])
        acts = judgeguard.look(chat([call("c2")]), CONNECTED, NOW, turn_started=NOW - 5, approve="assisted", asked=lambda ident: ident == "c1", assisted=True)
        self.assertEqual(kinds(acts), ["deny", "cancel"], "a call the harness did not leave to Copilot is still refused")


class PreflightTests(unittest.TestCase):
    def root_state(self, on: Any, **schema: Any) -> Dict[str, Any]:
        return {"config": {"values": {"canvasesEnabled": on}, "schema": {"properties": {"canvasesEnabled": dict(schema)}}}}

    def test_canvases_off_is_off_and_a_policy_that_holds_it_is_policy(self) -> None:
        self.assertEqual(judgeguard.preflight(self.root_state(False), Path("/nowhere")), "off")
        self.assertEqual(judgeguard.preflight({}, Path("/nowhere")), "off")
        self.assertEqual(judgeguard.preflight(None, Path("/nowhere")), "off")
        self.assertEqual(judgeguard.preflight(self.root_state(False, readOnly=True), Path("/nowhere")), "policy")

    def test_the_extension_files_missing_or_changed_are_told_apart_and_good_ones_pass(self) -> None:
        on = self.root_state(True)
        with mock.patch.object(judgeguard, "extension_problem", return_value="missing"):
            self.assertEqual(judgeguard.preflight(on, Path("/nowhere")), "missing")
        with mock.patch.object(judgeguard, "extension_problem", return_value="changed"):
            self.assertEqual(judgeguard.preflight(on, Path("/nowhere")), "changed")
        with mock.patch.object(judgeguard, "extension_problem", return_value=""):
            self.assertIsNone(judgeguard.preflight(on, Path("/nowhere")))

    def test_the_real_check_reads_the_files_and_the_integrity_list(self) -> None:
        import tempfile
        import integrity
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.assertEqual(judgeguard.extension_problem(root), "missing")
            place = root / ".github" / "extensions" / "harness"
            place.mkdir(parents=True)
            (place / "extension.mjs").write_text("a", encoding="utf-8")
            (place / "hooks.mjs").write_text("b", encoding="utf-8")
            with mock.patch.object(integrity, "read", return_value={"files": {}}), mock.patch.object(integrity, "changes", return_value=[".github/extensions/harness/hooks.mjs (changed)", "other (changed)"]):
                self.assertEqual(judgeguard.extension_problem(root), "changed")
            with mock.patch.object(integrity, "read", return_value={"files": {}}), mock.patch.object(integrity, "changes", return_value=[".github/extensions/harness/hooks.mjs (gone)"]):
                self.assertEqual(judgeguard.extension_problem(root), "missing")
            with mock.patch.object(integrity, "read", return_value={"files": {}}), mock.patch.object(integrity, "changes", return_value=["other (changed)"]):
                self.assertEqual(judgeguard.extension_problem(root), "")
            with mock.patch.object(integrity, "read", side_effect=OSError("x")):
                self.assertEqual(judgeguard.extension_problem(root), "changed")  # unknown never passes


class GuardLinkCase(LinkCase):
    """The link against a fake host: a root state that says whether extensions load, a chat with a call that waits. The set-up only, no tests: other files build on it
    (test_extstartup, test_chatreclaim), and a class with tests imported there would be run there again by pytest, outside this file's setting."""

    def setUp(self) -> None:
        super().setUp()
        self.present: Dict[str, Any] = dict(CONNECTED, since=time.time() - 100)
        self.states[ahp.ROOT_CHANNEL] = {"config": {"values": {"canvasesEnabled": False}}}
        self.accepts = True
        self.root_fails = 0  # the next reads of the root state that the host answers with an error
        self.asked_ids: List[str] = []
        self.link.presence_of = self.presence  # as the service keys it: by the Copilot session id (`SESSION`, from the chat's turns), never by the chat's address (`ahp-session:/abc`)
        patch = mock.patch.object(judgeguard, "extension_problem", return_value="")
        patch.start()
        self.addCleanup(patch.stop)
        self.link.auto_on_at = time.monotonic()  # 1.9.2 (F2): the board has just tried to turn extensions on by itself; the tests of the refusal and of its button start from there (the automatic try has its own test below)

    def presence(self, session_id: str) -> Dict[str, Any]:
        self.asked_ids.append(session_id)
        return dict(self.present) if session_id in (SESSION, "sess-new") else {"state": "never"}

    def subscribe(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """The host takes `canvasesEnabled` from a root/configChanged it was told (an action has no id, so the table of answers never sees it)."""
        if params["channel"] == ahp.ROOT_CHANNEL and self.root_fails > 0:
            self.root_fails -= 1
            raise ahp.AhpError("subscribe: no answer in 20 s")
        if params["channel"] == ahp.ROOT_CHANNEL and self.accepts:
            for action in self.told():
                if action["type"] == "root/configChanged":
                    self.states[ahp.ROOT_CHANNEL]["config"]["values"].update(action["config"])
        return super().subscribe(params)

    def told(self) -> List[Dict[str, Any]]:
        return [dict(message["params"]["action"], channel=message["params"]["channel"]) for message in list(self.host.seen) if message.get("method") == "dispatchAction"]

    def bound(self) -> None:
        self.link.start()
        self.assertTrue(until(lambda: self.link.status()["bound"] == 1), self.link.status())
        self.assertTrue(until(lambda: self.chat in self.link.chats))

    def push_to(self, chat: str, action: Dict[str, Any]) -> None:
        self.host.push({"jsonrpc": "2.0", "method": "action", "params": {"channel": chat, "action": action}})

    def prepared_session(self, lifecycle: str) -> str:
        """A bound chat whose host session says `lifecycle` (the real snapshot of a new chat has `creating`, then the action `{"type": "session/ready"}`, test/spike/a1 of the 1.9.3 goal), a running turn that began `ARM_S + 15` s ago with a tool call, the extension never connected."""
        self.states[ahp.ROOT_CHANNEL]["config"]["values"]["canvasesEnabled"] = True
        self.present = NEVER
        started = datetime.fromtimestamp(time.time() - 45, timezone.utc).isoformat().replace("+00:00", "Z")
        self.states[self.chat] = chat([call("c1", status="running")], started=started)
        self.states[self.resource] = {"provider": "copilotcli", "title": "", "status": 1, "lifecycle": lifecycle, "activeClients": [], "chats": [{"resource": self.chat}], "defaultChat": self.chat}
        return self.resource

    def cancelled(self) -> List[Dict[str, Any]]:
        return [action for action in self.told() if action["type"] == "chat/turnCancelled"]


class GuardLinkTests(GuardLinkCase):
    def test_the_board_turns_the_hosts_extensions_on_by_itself_before_the_first_send_and_asks_once_a_minute(self) -> None:
        """1.9.2 (F2): a fresh host has extensions off, and the first task was refused for it. The board now tells the host to load them (as the button of the row would) and the send goes; a host that keeps them off is asked again only after a minute."""
        self.link.auto_on_at = -vslink.AUTO_ON_EVERY
        self.bound()
        self.link.dispatch("send", TASK, "hello")
        self.assertTrue(until(lambda: [action for action in self.told() if action["type"] == "chat/turnStarted"]), self.told())
        self.assertEqual([action["config"] for action in self.told() if action["type"] == "root/configChanged"], [{"canvasesEnabled": True}])
        self.assertNotIn("guard", self.link.chat_of(TASK))  # nothing was refused: no row says anything
        self.link.dispatch("send", TASK, "again") if until(lambda: self.link.check(TASK, "send") == "") else None
        self.assertEqual(len([action for action in self.told() if action["type"] == "root/configChanged"]), 1)

    def test_a_host_that_keeps_the_setting_off_is_asked_once_and_the_refusal_stands(self) -> None:
        self.link.auto_on_at = -vslink.AUTO_ON_EVERY
        self.accepts = False  # the host does not take it (a policy it did not say)
        self.bound()
        with self.assertRaises(vslink.Refused) as caught:
            self.link.dispatch("send", TASK, "hello")
        self.assertEqual(caught.exception.why, "unguarded")
        self.assertEqual(len([action for action in self.told() if action["type"] == "root/configChanged"]), 1)
        self.assertEqual(self.link.chat_of(TASK)["guard"]["why"], "off")

    def test_a_send_is_refused_while_extensions_are_off_and_the_reason_is_kept_for_the_task(self) -> None:
        self.bound()
        with self.assertRaises(vslink.Refused) as caught:
            self.link.dispatch("send", TASK, "hello")
        self.assertEqual(caught.exception.why, "unguarded")
        self.assertEqual([action for action in self.told() if action["type"] == "chat/turnStarted"], [])  # nothing reached the chat
        guard = self.link.chat_of(TASK)["guard"]
        self.assertEqual((guard["state"], guard["why"]), ("off", "off"))

    def test_a_board_whose_judging_service_does_not_run_sends_nothing(self) -> None:
        """Review A: with no service nothing could allow a call nor see one nobody judged, so the board that serves the link refuses every send (`noservice`); a link with no board (`guarding` off) sends as before."""
        self.states[ahp.ROOT_CHANNEL]["config"]["values"]["canvasesEnabled"] = True
        self.link.presence_of = None
        self.link.guarding = True
        self.bound()
        with self.assertRaises(vslink.Refused) as caught:
            self.link.dispatch("send", TASK, "hello")
        self.assertEqual(caught.exception.why, "unguarded")
        self.assertEqual(self.link.chat_of(TASK)["guard"]["why"], "noservice")
        with self.assertRaises(vslink.Refused):
            self.link.guard_on(TASK, False)  # Check again: still no service
        self.assertEqual([action for action in self.told() if action["type"] == "chat/turnStarted"], [])
        self.link.guarding = False
        self.link.dispatch("send", TASK, "hello")
        self.assertTrue(until(lambda: [action for action in self.told() if action["type"] == "chat/turnStarted"]))

    def test_turn_on_and_send_works_and_the_next_send_clears_the_reason(self) -> None:
        self.bound()
        with self.assertRaises(vslink.Refused):
            self.link.dispatch("send", TASK, "hello")
        self.assertEqual(self.link.guard_on(TASK), {"guard": "on"})
        self.assertIn({"type": "root/configChanged", "config": {"canvasesEnabled": True}, "channel": ahp.ROOT_CHANNEL}, self.told())
        self.assertNotIn("guard", self.link.chat_of(TASK))
        self.link.dispatch("send", TASK, "hello")
        self.assertTrue(until(lambda: [action for action in self.told() if action["type"] == "chat/turnStarted"]))  # a dispatch has no answer: it is on the wire a moment later
        self.assertEqual([action["message"]["text"] for action in self.told() if action["type"] == "chat/turnStarted"], ["hello"])

    def test_a_host_that_keeps_extensions_off_after_the_ask_is_a_policy(self) -> None:
        self.bound()
        self.accepts = False  # told, and the setting stays off
        with mock.patch.object(vslink.time, "sleep"):
            with self.assertRaises(vslink.Refused) as caught:
                self.link.guard_on(TASK)
        self.assertEqual(caught.exception.why, "unguarded")
        self.assertEqual(self.link.chat_of(TASK)["guard"]["why"], "policy")

    def test_a_root_state_that_cannot_be_read_is_not_switched_off(self) -> None:
        self.bound()  # work PC 2026-11-30: a send was refused as "switched off" while the extension of the chat was loaded and judging
        self.root_fails = 99
        self.present = NEVER
        with self.assertRaises(vslink.Refused) as caught:
            self.link.dispatch("send", TASK, "no extension is connected for this chat")
        self.assertEqual(caught.exception.why, "unguarded")
        guard = self.link.chat_of(TASK)["guard"]
        self.assertEqual((guard["state"], guard["why"], guard["reason"]), ("off", "unread", messages.text("guard.why.unread")))
        self.assertEqual([action for action in self.told() if action["type"] == "chat/turnStarted"], [])
        self.present = dict(CONNECTED, since=time.time() - 100)
        self.link.dispatch("send", TASK, "the extension of this chat is connected")
        self.assertTrue(until(lambda: [action for action in self.told() if action["type"] == "chat/turnStarted"]), self.told())

    def test_one_failed_read_of_the_root_state_is_read_again(self) -> None:
        self.states[ahp.ROOT_CHANNEL]["config"]["values"]["canvasesEnabled"] = True
        self.present = NEVER
        self.bound()
        self.root_fails = 1
        self.link.dispatch("send", TASK, "hello")
        self.assertTrue(until(lambda: [action for action in self.told() if action["type"] == "chat/turnStarted"]), self.told())
        self.root_fails = 99
        with self.assertRaises(vslink.Refused):
            self.link.guard_on(TASK, False)  # Check again while the host still cannot be read: refused, and said so
        self.assertEqual(self.link.chat_of(TASK)["guard"]["why"], "unread")

    def test_the_guard_answers_while_the_board_waits_for_a_slow_read_of_an_old_chat(self) -> None:
        """1.9.x, work PC 2026-12-01: after a board start each read of an old chat made the host resume that session (11-15 s); the guard ran in the same thread and the load question
        of a bound chat waited 6 minutes. The quick lane answers it while the slow lane still waits."""
        from test_vslink import summary
        self.states[ahp.ROOT_CHANNEL]["config"]["values"]["canvasesEnabled"] = True
        self.items[0]["modifiedAt"] = ahp.utc_stamp()  # the newest, and used just now: the link holds it (chat-reclaim)
        self.items += [summary("ahp-session:/old%d" % n, "ahp-chat:/old%d" % n, self.folder) | {"modifiedAt": "2026-10-0%dT10:00:00.000Z" % (n + 1)} for n in range(3)]
        reading = []
        plain = self.subscribe

        def slow(params: Dict[str, Any]) -> Dict[str, Any]:
            if str(params["channel"]).startswith("ahp-chat:/old"):
                reading.append(time.monotonic())
                time.sleep(4)
            return plain(params)

        self.host.answers["subscribe"] = slow
        sent: List[Any] = []
        real = ahp.Connection.dispatch

        def dispatch(conn: ahp.Connection, channel: str, action: Dict[str, Any]) -> None:
            sent.append((time.monotonic(), action))
            real(conn, channel, action)

        patch = mock.patch.object(ahp.Connection, "dispatch", dispatch)
        patch.start()
        self.addCleanup(patch.stop)
        self.new(name="job2")  # a task whose Copilot session no chat holds: the board reads the old chats to find it
        other = next(task for task in tasks.folders(self.root) if task != TASK)
        data = tasks.read(self.root, other)
        data["session_id"] = "sess-lost"
        atomic_write(tasks.state_file(self.root, other), data)
        self.bound()
        self.assertTrue(until(lambda: reading, 30))
        time.sleep(0.5)
        stamp = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        pushed = time.monotonic()
        self.push_to(self.chat, {"type": "chat/turnStarted", "turnId": "t9", "startedAt": stamp, "message": {"text": "go on"}})
        self.push_to(self.chat, {"type": "chat/toolCallStart", "turnId": "t9", "toolCallId": "q1", "toolName": judgeguard.CONSENT_TOOL, "displayName": "Extensions"})
        self.push_to(self.chat, {"type": "chat/toolCallReady", "turnId": "t9", "toolCallId": "q1", "confirmationTitle": "Allow Extension harness?",
                                 "invocationMessage": "Extension 'harness' (project:harness) wants to load with these permissions: register hooks.",
                                 "options": [{"id": "allow-once", "kind": "approve"}, {"id": "allow-extension-always", "kind": "approve"}]})
        answered = until(lambda: [(at, action) for at, action in list(sent) if action.get("toolCallId") == "q1"], 10)
        self.assertTrue(answered, sent)
        self.assertEqual(answered[0][1]["selectedOptionId"], "allow-extension-always")
        self.assertLess(answered[0][0] - pushed, 3.0)  # sent within the read of the old chat that was going on (4 s), not after it (the fake host reads it only when that read ends)

    def test_no_guard_without_the_hook_service_the_link_sends_as_before(self) -> None:
        self.link.presence_of = None
        self.bound()
        self.link.dispatch("send", TASK, "hello")
        self.assertTrue(until(lambda: [action for action in self.told() if action["type"] == "chat/turnStarted"]))  # a dispatch has no answer: it is on the wire a moment later
        self.assertEqual([action["message"]["text"] for action in self.told() if action["type"] == "chat/turnStarted"], ["hello"])

    def test_a_call_that_waits_for_copilot_in_a_bound_chat_is_denied_and_its_turn_cancelled(self) -> None:
        self.states[ahp.ROOT_CHANNEL]["config"]["values"]["canvasesEnabled"] = True
        self.states[self.chat] = chat([call("c1", command="rm -rf build")], started=ahp.utc_stamp())
        self.bound()
        self.assertTrue(until(lambda: [action for action in self.told() if action["type"] == "chat/turnCancelled"]), self.told())
        told = self.told()
        denied = [action for action in told if action["type"] == "chat/toolCallConfirmed"]
        self.assertEqual([(action["toolCallId"], action["approved"], action["channel"]) for action in denied], [("c1", False, self.chat)])
        stopped = [action for action in told if action["type"] == "chat/turnCancelled"]
        self.assertEqual([(action["turnId"], action["channel"]) for action in stopped], [("t9", self.chat)])
        self.assertLess(told.index(denied[0]), told.index(stopped[0]))  # the call first, then the turn
        guard = self.link.chat_of(TASK)["guard"]
        self.assertEqual((guard["state"], guard["call"]), ("unjudged", "rm -rf build"))
        time.sleep(1.3)
        self.assertEqual(len([action for action in self.told() if action["type"] == "chat/turnCancelled"]), 1)  # told once, not at every look

    def test_the_load_question_is_answered_and_the_wait_for_the_extension_counts_from_the_answer(self) -> None:
        self.states[ahp.ROOT_CHANNEL]["config"]["values"]["canvasesEnabled"] = True
        self.present = NEVER
        started = datetime.fromtimestamp(time.time() - judgeguard.ARM_S - 60, timezone.utc).isoformat().replace("+00:00", "Z")  # the work PC: the question came 41 s after the message
        self.states[self.chat] = chat([load_question("c1")], started=started)
        with mock.patch.object(judgeguard, "ARM_S", 2.0):
            self.bound()
            self.assertTrue(until(lambda: [action for action in self.told() if action["type"] == "chat/toolCallConfirmed"]), self.told())
            consent = [action for action in self.told() if action["type"] == "chat/toolCallConfirmed"]
            self.assertEqual([(action["approved"], action["selectedOptionId"]) for action in consent], [(True, "allow-extension-always")])
            with self.link.lock:  # the extension loaded, and a tool call came; the extension never said it is here
                parts = self.link.chats[self.chat]["state"]["activeTurn"]["responseParts"]
                parts[0]["toolCall"]["status"] = "completed"
                parts.append(call("c2", status="running"))
            self.link.guard_poke = True
            time.sleep(0.6)
            self.assertEqual([action for action in self.told() if action["type"] == "chat/turnCancelled"], [])  # not yet: ARM_S from the answer, not from the start of the turn
            self.assertTrue(until(lambda: [action for action in self.told() if action["type"] == "chat/turnCancelled"], 6), self.told())
        self.assertEqual(self.link.chat_of(TASK)["guard"]["state"], "nostart")

    def test_a_long_turn_whose_extension_is_connected_under_the_chat_s_copilot_session_id_runs_on(self) -> None:
        self.states[ahp.ROOT_CHANNEL]["config"]["values"]["canvasesEnabled"] = True
        started = datetime.fromtimestamp(time.time() - judgeguard.ARM_S - 5, timezone.utc).isoformat().replace("+00:00", "Z")
        self.states[self.chat] = chat([call("c1", status="running")], started=started)  # 2026-12-01 work PC: "did not connect within 30 s" while every extension was connected
        self.bound()
        self.link.guard_poke = True
        time.sleep(1.5)
        self.assertEqual([action for action in self.told() if action["type"] in ("chat/turnCancelled", "chat/toolCallConfirmed")], [])
        self.assertIn(SESSION, self.asked_ids)
        self.assertNotIn("guard", self.link.chat_of(TASK))

    def test_a_new_chat_prepared_for_45_s_is_not_stopped_and_is_stopped_ARM_S_after_session_ready_if_no_extension_comes(self) -> None:
        """1.9.3: the work PC prepares a new session 35 to 45 s; the tool call comes right after `session/ready`. No stop while `creating`; with no extension, ARM_S after ready (not after the turn began)."""
        resource = self.prepared_session("creating")
        with mock.patch.object(judgeguard, "ARM_S", 2.0):
            self.bound()
            self.link.guard_poke = True
            time.sleep(1.0)
            self.assertEqual(self.cancelled(), [])  # 45 s into the turn, a tool call, no extension: still preparing
            self.host.push({"jsonrpc": "2.0", "method": "action", "params": {"channel": resource, "action": {"type": "session/ready"}, "serverSeq": 30}})
            self.assertTrue(until(lambda: self.link.sess[resource]["state"].get("ready_at"), 5))
            self.link.guard_poke = True
            time.sleep(1.0)
            self.assertEqual(self.cancelled(), [])  # ARM_S counts from the ready, not from the turn start
            self.assertTrue(until(lambda: (setattr(self.link, "guard_poke", True), self.cancelled())[1], 6), self.told())
        self.assertEqual(self.link.chat_of(TASK)["guard"]["state"], "nostart")

    def test_a_re_read_of_the_session_between_ready_and_the_extension_keeps_ARM_S_counting_from_ready(self) -> None:
        """1.9.3: a held session state replaced by a read (an answer, a re-read of a waiting chat) keeps `ready_at`: the guard does not count from the turn start again."""
        resource = self.prepared_session("creating")
        with mock.patch.object(judgeguard, "ARM_S", 3.0):
            self.bound()
            self.host.push({"jsonrpc": "2.0", "method": "action", "params": {"channel": resource, "action": {"type": "session/ready"}, "serverSeq": 30}})
            self.assertTrue(until(lambda: self.link.sess[resource]["state"].get("ready_at"), 5))
            with self.link.lock:  # the read: the host's snapshot of the session now says ready and has no board marks
                held = self.link.sess[resource]
                fresh = ahp.trimmed_session({"lifecycle": "ready", "inputNeeded": []})
                vslink.carry_marks(held["state"], fresh)
                held["state"] = fresh
            self.assertTrue(fresh["ready_at"])
            self.link.guard_poke = True
            time.sleep(1.0)
            self.assertEqual(self.cancelled(), [])  # 45 s since the turn began, 1 s since ready, ARM_S 3 s
        old = {"ready_at": 5.0, "lifecycle": "ready", "creating_at": 0.0}
        self.assertEqual(vslink.carry_marks(old, ahp.trimmed_session({"inputNeeded": []}))["lifecycle"], "ready")  # a snapshot that says none
        self.assertEqual(vslink.carry_marks(old, ahp.trimmed_session({"lifecycle": "creating"}))["lifecycle"], "ready")  # a session that was ready does not go back
        again = vslink.carry_marks({"creating_at": 7.0, "lifecycle": "creating"}, ahp.trimmed_session({"lifecycle": "creating"}))
        self.assertEqual(again["creating_at"], 7.0)
        self.assertEqual(vslink.carry_marks(None, {"x": 1}), {"x": 1})

    def test_a_session_stuck_in_creating_is_stopped_as_nostart_after_the_limit_and_ARM_S(self) -> None:
        """1.9.3: a missed `session/ready` must not turn `nostart` off for good: after CREATING_MAX the session counts as ready, and ARM_S counts from there."""
        self.prepared_session("creating")
        with mock.patch.object(judgeguard, "ARM_S", 1.5), mock.patch.object(vslink, "CREATING_MAX", 2.0):
            self.bound()
            self.link.guard_poke = True
            time.sleep(1.0)
            self.assertEqual(self.cancelled(), [])  # inside the limit
            self.assertTrue(until(lambda: (setattr(self.link, "guard_poke", True), self.cancelled())[1], 8), self.told())
        self.assertEqual(self.link.chat_of(TASK)["guard"]["state"], "nostart")

    def test_a_new_chat_that_connects_after_a_long_preparation_runs_on(self) -> None:
        resource = self.prepared_session("creating")
        self.present = dict(CONNECTED, since=time.time())
        with mock.patch.object(judgeguard, "ARM_S", 2.0):
            self.bound()
            self.host.push({"jsonrpc": "2.0", "method": "action", "params": {"channel": resource, "action": {"type": "session/ready"}, "serverSeq": 30}})
            self.assertTrue(until(lambda: self.link.sess[resource]["state"].get("ready_at"), 5))
            time.sleep(3.0)
            self.link.guard_poke = True
            time.sleep(1.0)
        self.assertEqual(self.cancelled(), [])

    def test_an_old_chat_with_no_creating_phase_is_stopped_as_before(self) -> None:
        self.prepared_session("")
        with mock.patch.object(judgeguard, "ARM_S", 2.0):
            self.bound()
            self.link.guard_poke = True
            self.assertTrue(until(lambda: (setattr(self.link, "guard_poke", True), self.cancelled())[1], 6), self.told())

    def test_a_chat_being_made_is_at_the_judge_step_until_its_extension_connects(self) -> None:
        resource, chat_id = "ahp-session:/zzz", "ahp-chat:/zzz"
        self.link.created.append({"name": "new", "kind": "task", "session": resource, "chat": chat_id, "stage": "sent", "made_at": "2026-11-29T10:00:00Z", "stage_at": "2026-11-29T10:00:01Z"})
        self.link.sessions[resource] = {"resource": resource, "status": ahp.IDLE}  # listed by the host: the next step would be `opening`
        self.present = NEVER
        self.link.chats[chat_id] = {"state": {"turns": [], "activeTurn": {"id": "t1", "startedAt": ahp.utc_stamp(), "responseParts": []}}, "tool_at": ""}
        self.assertEqual(self.link.making()[0]["stage"], "opening")  # no model call yet: its Copilot session id, and so its extension, cannot be known
        self.link.chats[chat_id]["state"]["activeTurn"]["usage"] = {"_meta": {"vscode.modelCall": {"sdkSessionId": "sess-new"}}}  # the first model call names it
        self.assertEqual((self.link.making()[0]["stage"], self.link.made_stage("new")), ("judge", "judge"))
        self.assertIn("sess-new", self.asked_ids)
        self.present = dict(CONNECTED)
        self.assertEqual((self.link.making()[0]["stage"], self.link.made_stage("new")), ("opening", "opening"))
        self.link.presence_of = None  # no guard: the step is never shown
        self.present = NEVER
        self.assertEqual(self.link.making()[0]["stage"], "opening")
        self.link.created[0]["stage"] = "asking"
        self.link.presence_of = self.presence
        self.assertEqual(self.link.making()[0]["stage"], "asking")  # only a chat that was sent is waiting for its judge

    def test_a_refused_send_is_kept_in_memory_and_goes_after_turn_on_and_never_to_the_page(self) -> None:
        self.bound()
        with self.assertRaises(vslink.Refused):
            self.link.dispatch("send", TASK, "secret words", {"id": "m1"}, [{"name": "a.txt"}])
        self.assertNotIn("secret words", repr(self.link.chat_of(TASK)))
        self.assertNotIn("secret words", repr(self.link.making()))
        self.link.guard_on(TASK)
        kept = self.link.take_refused(TASK)
        self.assertEqual((kept["kind"], kept["text"], kept["model"], kept["attachments"]), ("send", "secret words", {"id": "m1"}, [{"name": "a.txt"}]))
        self.assertIsNone(self.link.take_refused(TASK))  # once
        self.link.dispatch("send", TASK, kept["text"], kept["model"])
        self.assertTrue(until(lambda: [action for action in self.told() if action["type"] == "chat/turnStarted"]))

    def test_check_again_asks_nothing_of_the_host_and_still_refuses_while_the_setting_is_off(self) -> None:
        self.bound()
        with self.assertRaises(vslink.Refused) as caught:
            self.link.guard_on(TASK, False)
        self.assertEqual(caught.exception.why, "unguarded")
        self.assertEqual([action for action in self.told() if action["type"] == "root/configChanged"], [])
        self.assertEqual(self.link.chat_of(TASK)["guard"]["why"], "off")  # not `policy`: nothing was told, so nothing is known to hold it
        self.states[ahp.ROOT_CHANNEL]["config"]["values"]["canvasesEnabled"] = True  # the person turned it on in the editor
        self.assertEqual(self.link.guard_on(TASK, False), {"guard": "on"})
        self.assertNotIn("guard", self.link.chat_of(TASK))

    def test_a_new_task_the_guard_refused_is_made_again_with_what_the_board_kept_of_it(self) -> None:
        made = {"name": "new", "kind": "task", "source": "s", "lang": "en", "permission": "p", "model": {"id": "m1"}, "text": "do it", "session": "ahp-session:/q", "stage": "refused", "error": "off",  # `_create` keeps the guard's code as the error (the lab copy: a row refused as "off" was never made again)
                "made_at": "x", "stage_at": "x", "stage_clock": 0}
        self.link.created.append(made)
        self.link.refused_files["new"] = [{"name": "a.txt"}]
        self.assertTrue(self.link.remake("new"))
        job = self.link.jobs.get_nowait()
        self.assertEqual((job.kind, job.text, job.model, job.attachments, job.plan["approve"], job.plan["again"]), ("create", "do it", {"id": "m1"}, [{"name": "a.txt"}], judgeguard.DEFAULT, False))
        self.assertEqual((made["stage"], made["error"]), ("asking", ""))
        self.assertFalse(self.link.remake("new"))  # it is being made now
        self.assertFalse(self.link.remake("other"))

    def test_the_page_is_given_the_reason_in_words_for_each_state(self) -> None:
        from core import messages
        for state, why, call, key, args in (("off", "policy", "", "guard.why.policy", {}), ("off", "missing", "", "guard.why.missing", {}), ("nostart", "never", "", "guard.reason.nostart", {"seconds": 30}),
                                            ("lost", "end", "", "guard.reason.lost", {"time": "-", "why": messages.text("guard.gone.end")}), ("unjudged", "", "rm x", "guard.reason.unjudged", {"command": "rm x"})):
            self.link.guards[TASK] = {"state": state, "why": why, "at": "t", "call": call}
            self.assertEqual(vslink.guard_view(self.link.guards[TASK])["reason"], messages.text(key, **args), state)

    def test_a_chat_on_allow_all_is_put_back_and_a_session_of_the_board_is_known_by_its_tail(self) -> None:
        self.states[ahp.ROOT_CHANNEL]["config"]["values"]["canvasesEnabled"] = True
        self.states[self.chat] = dict(chat_state(SESSION), config={"values": {"autoApprove": "autoApprove"}})
        self.bound()
        self.assertTrue(until(lambda: [action for action in self.told() if action["type"] == "chat/configChanged"]), self.told())
        self.assertEqual([action["config"] for action in self.told() if action["type"] == "chat/configChanged"], [{"autoApprove": "default"}])
        with mock.patch.object(vslink, "RESET_EVERY", 1):  # review A: a chat switched to Allow all again is put back again within seconds, not once a minute
            with self.link.lock:
                self.link.chats[self.chat]["state"]["config"] = {"values": {"autoApprove": "autoApprove"}}  # the host tells the board of a second switch
            self.link.guard_poke = True
            self.assertTrue(until(lambda: len([action for action in self.told() if action["type"] == "chat/configChanged"]) >= 2, 5), self.told())
        self.assertTrue(self.link.knows_session("abc"))  # ahp-session:/abc: a host that does not tell the two ids apart
        self.assertTrue(self.link.knows_session(SESSION))  # the Copilot session id the chat's turns name: what a hook sends (2026-12-01, the work PC: every real host has two ids)
        self.assertFalse(self.link.knows_session("elsewhere"))
        self.assertFalse(self.link.knows_session(""))


class MakingRowTests(unittest.TestCase):
    def test_a_refused_new_task_row_gets_the_reason_and_the_code_of_its_button(self) -> None:
        from modules.task import boardserve

        row = {"name": "n1", "stage": "refused", "error": "off"}
        self.assertTrue(boardserve.guarded_making(row, {"state": "off", "why": "off"}))
        self.assertEqual((row["error"], row["guard"]), (messages.text("guard.why.off"), "off"))
        row = {"name": "n2", "stage": "refused", "error": "changed"}
        self.assertTrue(boardserve.guarded_making(row, {"state": "off", "why": "changed"}))
        self.assertEqual(row["guard"], "changed")
        other = {"name": "n3", "stage": "refused", "error": "copilot"}
        self.assertFalse(boardserve.guarded_making(other, {}))
        self.assertEqual(other, {"name": "n3", "stage": "refused", "error": "copilot"})
        off_but_no_guard = {"name": "n4", "stage": "refused", "error": "off"}
        self.assertFalse(boardserve.guarded_making(off_but_no_guard, {}))  # "off" from the host itself, not the guard's: told as the host's words


if __name__ == "__main__":
    unittest.main()


class CatchUpTests(unittest.TestCase):
    """1.9.x: the quick lane applies the host's actions while the slow lane waits for a snapshot; the snapshot is then caught up with what came after its answer, and only that."""

    def test_only_the_actions_after_the_answer_of_the_snapshot_are_applied_to_it(self) -> None:
        import tempfile
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as folder:
            link = vslink.VsLink(Path(folder), opener=lambda: None, persist=False)
            chat = "ahp-chat:/c"

            def note(arrived: int, call: str) -> Dict[str, Any]:
                return {"method": "action", "params": {"channel": chat, "action": {"type": "chat/toolCallStart", "turnId": "t1", "toolCallId": call, "toolName": "bash"}}, ahp.ARRIVED: arrived}

            link._notice(note(4, "c0"))  # came before the snapshot's answer (number 5): the snapshot has it
            link._notice(note(6, "c1"))  # came after it: the snapshot lacks it
            snapshot = {"turns": [], "activeTurn": {"id": "t1", "responseParts": [{"kind": "toolCall", "toolCall": {"toolCallId": "c0", "toolName": "bash", "status": "streaming"}}]}}
            with link.lock:
                link.chats[chat] = {"state": snapshot, "tool_at": ""}
                link._caught_up(SimpleNamespace(snapped={chat: 5}), chat, snapshot)
            self.assertEqual([part["toolCall"]["toolCallId"] for part in snapshot["activeTurn"]["responseParts"]], ["c0", "c1"])
            plain = {"turns": [], "activeTurn": {"id": "t1", "responseParts": []}}
            link._caught_up(SimpleNamespace(), chat, plain)  # a connection that numbers nothing: as before, nothing applied
            self.assertEqual(plain["activeTurn"]["responseParts"], [])


class SessionReadyTests(unittest.TestCase):
    def test_the_snapshot_keeps_the_lifecycle_and_session_ready_ends_the_creating_phase(self) -> None:
        """The shapes are the real ones of test/spike/a1-newchat-baseline.jsonl: a snapshot with `lifecycle: creating`, and the action `{"type": "session/ready"}`."""
        state = ahp.trimmed_session({"provider": "copilotcli", "title": "", "status": 1, "lifecycle": "creating", "activeClients": [], "chats": [], "defaultChat": "ahp-chat:/x"})
        self.assertEqual(state["lifecycle"], "creating")
        self.assertEqual(ahp.trimmed_session({"title": "old"})["lifecycle"], "")  # an old session: no creating phase
        before = time.time()
        ahp.reduce_session(state, {"type": "session/ready"})
        self.assertEqual(state["lifecycle"], "ready")
        self.assertGreaterEqual(state["ready_at"], before)
