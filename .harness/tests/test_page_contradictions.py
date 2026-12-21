"""1.9.32: the walk of 2026-12-11 found places of the board that contradict each other. Each class is one finding's fix:
a button that needs a chat (W3-07, W1-07, W5-14, W3-18, W5-11, W10-12), the delivery of a round that is over (W9-06), the page of an archived task (W5-18), the count of "wait for you" (W5-01),
a held call behind another wait (W14-02, W8-15, W5-30), and old held calls after a promote (W2-12). The delivery on an unconfirmed requirement (W4-02) is in test_accept.py."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from taskcase import NAME, SESSION, TASK
from test_accept import SUMMARY, AcceptCase

from core import approvals, outbox
from modules.task import taskboard, taskdesk, tasklife, taskreopen

WEB = Path(__file__).resolve().parents[1] / "engine" / "modules" / "task" / "web"
NODE = shutil.which("node")


def source(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


def lines_of(text: str, *starts: str) -> str:
    """The whole lines of `text` that start with one of `starts` (one definition each), in the order asked."""
    out = []
    for start in starts:
        found = [line for line in text.splitlines() if line.startswith(start)]
        assert len(found) == 1, start
        out.append(found[0])
    return "\n".join(out)


def between(text: str, start: str, end: str) -> str:
    a = text.index(start)
    return text[a:text.index(end, a)]


# The pure part of common.js that the board, the task page and Super read (one answer each).
COMMON = ("function stateOf(", "const HELD_WHYS =", "const heldCall =", "const waitsForYou =", "const CONTROLS =", "const CHAT_ACTIONS =", "const TALK =", "const isHot =",
          "const chatGone =", "const chatNew =", "const needsChat =", "const newChatNow =", "const guardNewChat =")


class JsCase(unittest.TestCase):
    def run_js(self, body: str) -> None:
        if not NODE:
            self.skipTest("node is not installed")
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "check.js"
            file.write_text("const assert = require('assert');\nconst SERVE = {runs: () => true};\n" + lines_of(source("common.js"), *COMMON) + "\n" + body + "\nconsole.log('ok');\n", encoding="utf-8")
            done = subprocess.run([NODE, str(file)], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)
        self.assertIn("ok", done.stdout)


class ChatButtonTests(JsCase):
    """W3-07, W1-07, W5-14, W3-18, W5-11, W10-12: one answer to "can a chat take this press?" (common.js `needsChat`), read by the list row, the task page and Super."""

    PARTS = r"""
const t = (key) => key, h = (tag, attrs, ...kids) => ({tag, attrs: attrs || {}, kids, classList: {contains: () => false, add() {}}, addEventListener() {}, getAttribute: (name) => (attrs || {})[name] || null});
const DATA = {serve: {}}, live = true, CONTROLS_ = CONTROLS, DANGER = ["close", "archive"], INTENT = undefined, ACTIONS = {call: () => Promise.resolve()};
const waitTip = () => "", waitText = () => "", whyWord = () => "", handedOff = () => false, errored = (row) => row.state === "error" || Boolean(row.chat && row.chat.guard);
const needs = (row) => row.status !== "closed" && (waitsForYou(row) || errored(row));
const stub = (more) => Object.assign({classList: {contains: () => true, add() {}}, getAttribute: () => "tip", disabled: false}, more);
const needButton = (row, item) => stub({kind: "need", action: item.action});
const actionButton = (row, item) => stub({kind: "action", action: item.action});
const goOnButton = (name, cls) => stub({kind: "goon", cls});
"""

    def parts(self) -> str:
        return self.PARTS + between(source("board.js"), "  function parts(row) {", "  // 1.9.5: the ⋯ menu holds") + "\n"

    def test_the_list_row_offers_no_chat_button_for_a_task_with_no_chat_but_the_new_chat(self) -> None:
        self.run_js(self.parts() + r"""
const nochat = {bound: false, why: "no-chat"};
// W10-12: a stopped task with no chat: Reply... opened a page where it is grey; now the row goes on in a new chat
let got = parts({name: "a", status: "open", state: "waiting", waiting: "w", waiting_why: "stopped", chat: nochat, actions: [{action: "answer"}, {action: "pause"}]});
assert.strictEqual(got.main.kind, "goon");
// the same task with its chat: the answer is the row's button, as before
got = parts({name: "a", status: "open", state: "waiting", waiting: "w", waiting_why: "stopped", chat: {bound: true}, actions: [{action: "answer"}, {action: "pause"}]});
assert.strictEqual(got.main.kind, "need"); assert.strictEqual(got.main.action, "answer");
// W10-12: an agent's question with no chat: no "take it back" (it fails with Not done), the new chat
got = parts({name: "b", status: "open", state: "waiting", waiting: "w", waiting_why: "asking", chat: nochat, actions: [{action: "pause"}]});
assert.strictEqual(got.main.kind, "goon");
// W3-18: a question with its chat: the button says Answer..., the question's own name, and the hover is the question and what the click does
got = parts({name: "c", status: "open", state: "waiting", waiting: "w", waiting_why: "asking", waiting_tip: "Which table?", chat: {bound: true}, actions: [{action: "pause"}]});
assert.strictEqual(got.main.kids[0], "board.action.question");
assert.strictEqual(got.main.attrs.title, "Which table?\nboard.answer.retake");
// W5-11: a linked chat that lost its extension for good: the row has the task page's way on, a new chat
got = parts({name: "d", status: "open", state: "error", chat: {bound: true, guard: {state: "nostart"}}, actions: [{action: "pause"}]});
assert.strictEqual(got.main.kind, "goon");
// a decision that needs no chat stays the row's button with no chat
got = parts({name: "e", status: "open", state: "waiting", waiting: "w", waiting_why: "req", chat: nochat, actions: [{action: "confirm-req"}, {action: "pause"}]});
assert.strictEqual(got.main.action, "confirm-req");
""")

    def test_the_one_answer(self) -> None:
        self.run_js(r"""
const gone = {chat: {bound: false, why: "no-chat"}}, there = {chat: {bound: true}};
for (const action of ["answer", "stop", "question", "confirm", "steer"]) { assert.strictEqual(needsChat(gone, action), true, action); assert.strictEqual(needsChat(there, action), false, action); }
assert.strictEqual(needsChat(gone, "send"), false);  // Send's panel lets the person copy the message
assert.strictEqual(needsChat(gone, "accept"), false);
assert.strictEqual(newChatNow(gone), true); assert.strictEqual(newChatNow(Object.assign({starting: {what: "newchat"}}, gone)), false);
""")

    def test_the_task_page_and_super_read_the_same_answer(self) -> None:
        common, desk, sup = source("common.js"), source("desk.js"), source("super.js")
        self.assertIn("  if (needsChat(row, item.action)) {", common)  # every action button of every place
        self.assertIn('const noChat = needsChat(actionRow(), "answer");', desk)  # W1-07: Not yet opens the reply box: off with the reason when there is no chat
        self.assertIn("&& !noChat;", desk)
        self.assertIn('if (code === "nostart" && guardNewChat(desk)) {', desk)  # W5-11: the guard card and the row ask the same
        self.assertIn('if (item.why === "asking" && !needsChat(row, "stop")) nodes.push(...askStop(item));', sup)  # W3-07: no Stop that stops nothing
        self.assertIn('nodes.push(goOnButton(item.task, "sa-goon"))', sup)
        self.assertIn('!entry.done && !needsChat(rowFor(entry.item.task), "answer") ?', sup)  # Super's Reply... box talks to the chat too


class RoundDeliveryTests(AcceptCase):
    """W9-06: a reopened task offered the Accept of the round before (its old delivery): the delivery belongs to the round that was closed."""

    def test_reopen_drops_the_delivery_of_the_closed_round(self) -> None:
        self.new(kind="rca")
        self.deliver("--summary", SUMMARY)
        self.stop()
        self.assertEqual(self.board().act("accept", NAME, "act")["status"], "closed")
        self.assertIn("deliver", self.data(), "closing keeps it, for the record of the round")
        taskreopen.reopen(self.root, TASK)
        self.assertNotIn("deliver", self.data())
        self.run_cli("task", "open", NAME, "--session-id", SESSION)  # an agent picks the reopened task up
        self.prompt("one more look")
        self.stop()
        self.assertEqual(tasklife.waiting(self.root, TASK, self.data())["why"], "stopped", "not the old round's Accept")

    def test_a_new_round_opened_by_an_agent_drops_it_too(self) -> None:
        self.promoted()
        self.stop()
        self.assertEqual(tasklife.waiting(self.root, TASK, self.data())["why"], "accept")
        self.assertEqual(self.board().act("accept", NAME, "act")["status"], "closed")
        self.run_cli("task", "open", NAME, "--session-id", SESSION)
        data = self.data()
        self.assertEqual(data["round"], 2)
        self.assertNotIn("deliver", data)
        self.stop()
        self.assertNotEqual(tasklife.waiting(self.root, TASK, self.data())["why"], "accept")


class GoneTaskPageTests(unittest.TestCase):
    """W5-18: the page of a task archived while it was open offered Reopen, which could only fail, and showed the engine's backticks."""

    def test_no_reopen_on_a_task_that_is_gone_and_no_backticks(self) -> None:
        desk = source("desk.js")
        self.assertIn('const canReopen = served() && !ui.gone && full.status === "closed"', desk)
        gone = between(desk, "  function pullFailed(error) {", "  if (typeof SERVE")
        self.assertIn('ui.reopen.set("", () => null);', gone)
        self.assertIn("plainWords(error.message)", gone)


class WaitForYouCountTests(JsCase, AcceptCase):
    """W5-01: "wait for you" was counted three ways. One function (common.js `waitsForYou`); the list's "Needs you" is it and the tasks in error."""

    def test_one_definition(self) -> None:
        self.run_js(r"""
const rows = [{status: "open", state: "waiting"}, {status: "open", state: "error"}, {status: "open", state: "working"}, {status: "closed", state: "closed"}, {status: "open", state: "waiting", waiting_why: "go-req"}];
assert.strictEqual(rows.filter(waitsForYou).length, 2);
""")

    def test_every_place_reads_it(self) -> None:
        board, sup, panels = source("board.js"), source("super.js"), source("wbpanels.js")
        self.assertIn("return (rows || []).filter(waitsForYou).length;", sup)  # the Super button's badge and the Runtime rail
        self.assertIn("{waiting: waiting(rowsNow())}", sup)  # the Super head counts the board's rows, not another answer's avatars
        self.assertIn("const waiting = rows.filter(waitsForYou);", board)  # the numbers card
        self.assertIn("return row.status !== \"closed\" && (waitsForYou(row) || errored(row));", board)  # the list's Needs you
        self.assertIn("list.filter((info) => waitsForYou(info.row))", panels)  # the Runtime panel
        self.assertNotIn('stateOf(row, true) === "waiting").length', sup)

    def test_task_list_counts_the_same(self) -> None:
        self.new(kind="rca")
        self.stop()
        self.assertEqual(tasklife.list_tasks(self.root)["waiting"], 1)
        self.prompt("go on")
        self.assertEqual(tasklife.list_tasks(self.root)["waiting"], 0)


class HeldCallEverywhereTests(AcceptCase):
    """W14-02, W8-15, W5-30: a call held behind another wait (a question, the requirement) shows everywhere, from one count (`tasklife.held_waits`, put on every row as `held_calls`)."""

    def held(self) -> str:
        return approvals.request(self.root, "vscode", SESSION, "tk comment T-1 x", 10, file=approvals.ACTIONS, extra={"system": "tk", "env": "none", "verb": "write", "task": TASK})

    def asking(self) -> None:
        from core.paths import utc_now

        tasklife.set_waiting(self.root, TASK, {"why": "asking", "since": utc_now()})  # the hook's mark of the agent's own question

    def test_a_question_and_a_held_call_have_the_count_on_every_row(self) -> None:
        self.new(kind="rca")
        code = self.held()
        approvals.wait_mark(self.root, code, "running", 10, file=approvals.ACTIONS)
        self.asking()
        row = next(item for item in tasklife.list_tasks(self.root)["tasks"] if item["name"] == NAME)
        self.assertEqual((row["waiting_why"], row.get("held_calls")), ("asking", 1))
        rows, _problems = taskboard.board_rows(self.root, False, 0, ("approve-action",), rewrite=False)
        self.assertEqual(next(item for item in rows["tasks"] if item["task"] == TASK).get("held_calls"), 1)
        self.assertEqual(taskdesk.desk(self.root, NAME, ("approve-action",))["held_calls"], 1)
        self.assertIn(taskboard.say("board.text.held", state=row["waiting"], n=1), taskboard.table(tasklife.list_tasks(self.root)))  # `task list --text`

    def test_a_call_the_agent_went_on_without_is_no_count(self) -> None:
        self.new(kind="rca")
        self.held()
        self.deliver("--summary", SUMMARY)  # it delivered: the call is left behind
        row = next(item for item in tasklife.list_tasks(self.root)["tasks"] if item["name"] == NAME)
        self.assertNotIn("held_calls", row)

    def test_the_pages_read_the_count(self) -> None:
        common, sup = source("common.js"), source("super.js")
        self.assertIn("(HELD_WHYS.includes(row.waiting_why) || row.held_calls > 0) && !row.promoted_wait", common)
        self.assertIn("HELD_WHYS.includes(item.why) || heldCall(rowFor(item.task)) ? heldMark(11) : null", sup)  # W8-15: Super's card shows the shield of a call held behind the requirement


class CloseDialogWordsTests(unittest.TestCase):
    """W14-02: the Close dialog counts every pending call that Close voids (`accept.held`), which is not what the shield counts (the calls the agent waits for). Its words say what the number is."""

    def test_the_close_words_say_closing_voids_the_calls(self) -> None:
        from core import messages

        en, zh = messages.table("en"), messages.table("zh")
        for key in ("board.accept.held.title", "board.accept.held.title.one", "serve.close.held", "accept.held"):
            self.assertIn("void", en[key].lower(), key)
            self.assertNotIn("wait", en[key].lower(), key)
            self.assertIn("作废", zh[key], key)
            self.assertNotIn("等你", zh[key], key)
        self.assertIn("{n}", en["board.accept.held.title"])
        self.assertIn("{count}", en["serve.close.held"])


class PromoteLeavesOldCallsTests(AcceptCase):
    """W2-12: after a promote the stage was Done with no Accept: four calls the agent had ended earlier turns on stayed waits of the person's."""

    def test_after_the_promote_the_old_held_calls_are_left_and_accept_comes(self) -> None:
        self.ready()
        code = approvals.request(self.root, "vscode", SESSION, "rm /tmp/x.txt", 10, file=approvals.ACTIONS, extra={"system": "terminal", "env": "none", "verb": "write", "task": TASK})
        self.stop()  # the agent ended its turn on the held call (`outbox.agent_ended`)
        self.assertEqual(outbox.agent_place(approvals.find(self.root, code, 10, file=approvals.ACTIONS)), "ended")
        self.prompt("go on without it")
        self.fetch("repo_b/src/a.sql")
        self.dev("repo_b/src/a.sql", "select 1, 2;\n")
        self.run_cli("task", "promote", "--dry-run")
        self.approve_promote()
        self.run_cli("task", "promote")
        self.assertEqual(outbox.agent_place(approvals.find(self.root, code, 10, file=approvals.ACTIONS)), "away", "the promote itself leaves it")
        self.stop()
        self.assertEqual(tasklife.waiting(self.root, TASK, self.data())["why"], "accept")
        desk = taskdesk.desk(self.root, NAME, ("accept", "approve-action"))
        self.assertIn("accept", [item["action"] for item in desk["actions"]])
        self.assertTrue(all(item["moved_on"] for item in desk["outbox"]), "the cards stay, to approve or dismiss, not as waits")


class OneRequirementRuleTests(unittest.TestCase):
    """1.9.32: whether a task stands on a confirmed requirement is `tasks.needs_req` (full tier, or kind `other`); the page reads the server's answer, never the tier by itself."""

    def test_the_rule(self) -> None:
        from core import tasks

        cases = {("full", "dev"): True, ("full", "test"): False, ("full", "fix"): False, ("medium", "other"): True, ("light", "other"): True, ("medium", "rca"): False, ("medium", "design"): False, ("light", "qa"): False}
        self.assertEqual({key: tasks.needs_req({"tier": key[0], "kind": key[1]}) for key in cases}, cases)
        self.assertIs(taskdesk.needs_req({"tier": "medium", "kind": "other"}), True)

    def test_the_page_reads_the_one_rule(self) -> None:
        code = source("desk.js")
        self.assertNotIn('tier !== "full"', code)
        self.assertNotIn('tier === "full"', code)
        self.assertIn("desk.needs_req ? null :", code)  # the Confirm button on the requirement tab: only where nothing waits on it
        self.assertIn('item.action === "confirm-req" && !desk.needs_req', code)  # a wait, not an optional button, where the rule says so


if __name__ == "__main__":
    unittest.main()
