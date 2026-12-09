"""Step 9b of the super agent rework: what is inside a wait card and a proposal card (super.js, super.css, superview.py, superpreview.py).
The page code is read as text (super.js is one closure that needs the whole page); the server parts run for real."""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path
from typing import Any, Dict

import support  # noqa: F401 - puts the engine on the path
from taskcase import TASK
from test_superpreview import PreviewCase
from test_superview import result, row

from modules.task import superpreview, superview

WEB = Path(__file__).resolve().parents[1] / "engine" / "modules" / "task" / "web"
CORE = Path(__file__).resolve().parents[1] / "engine" / "core"
REGISTRY = Path(__file__).resolve().parents[1] / "registry.json"


def source(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


def tables() -> list:
    return [json.loads((CORE / f"messages.{lang}.json").read_text(encoding="utf-8")) for lang in ("en", "zh")]


def body_of(script: str, head: str) -> str:
    """The text of one function of super.js, from its head to the next function at the same indent."""
    start = script.index(head)
    end = script.index("\n    function ", start + len(head))
    return script[start:end]


class CardWordsTests(unittest.TestCase):
    NEW = ("super.reply.go.ph", "super.call.no.title", "super.call.no.later", "super.call.no.command", "super.call.no.other", "super.call.no.ph", "super.call.no.go", "super.autorun.start", "super.autorun.start.tip",
           "super.preview.all", "super.preview.all.plan", "super.preview.all.req", "super.preview.all.none", "super.preview.all.cut", "super.act.report")

    def test_the_new_keys_are_in_both_languages_with_the_same_places_and_the_page_uses_each(self) -> None:
        en, zh = tables()
        text = source("super.js")
        for key in self.NEW:
            self.assertIn(key, en, key)
            self.assertIn(key, zh, key)
            self.assertEqual(set(re.findall(r"\{(\w+)\}", en[key])), set(re.findall(r"\{(\w+)\}", zh[key])), key)
            self.assertTrue(f'"{key}"' in text or key in ("super.preview.all.plan", "super.preview.all.req"), key)
        self.assertIn('"super.preview.all.plan" : "super.preview.all.req"', text)

    def test_no_chinese_in_the_page_files(self) -> None:
        for name in ("super.js", "super.css", "superfeed.css"):
            self.assertIsNone(re.search("[一-鿿]", source(name)), name)

    def test_the_asking_words_on_the_card_and_on_the_task_page_say_the_same_way_out(self) -> None:
        for table in tables():
            card, page = table["super.ask.vs"], table["desk.wait.asking"]
            self.assertNotIn("task page", card.lower())
            self.assertNotIn("任务页", card)
            self.assertNotIn("Answer it there", page)
        en, _ = tables()
        for words in (en["super.ask.vs"], en["desk.wait.asking"]):
            self.assertIn("cannot answer", words)
            self.assertIn("chat", words)
            self.assertIn("stop", words.lower())

    def test_keys_are_in_the_same_order_in_both_files(self) -> None:
        en, zh = tables()
        self.assertEqual([k for k in en if k in self.NEW], [k for k in zh if k in self.NEW])


class ReplyBoxTests(unittest.TestCase):
    def test_stopped_and_cancelled_cards_have_the_reply_box_and_no_reply_in_chat_button(self) -> None:  # change 1
        script = source("super.js")
        self.assertIn('const REPLIES = (item) => Boolean(item) && (item.why === "stopped" || item.why === "cancelled")', script)
        self.assertIn("const reply = SAYS(entry.item) || REPLIES(entry.item) ?", script)  # F26: a Reply button opens the 1:1 view of the task; the bare box stays only in the pop-out
        self.assertIn("function openOne(entry)", script)
        self.assertIn("(REPLIES(item) || SAYS(item)) ? known.get(item.id) : null", script)  # the pop-out too
        self.assertIn("const toChat = hasSay(entry.item) && !REPLIES(entry.item) ?", script)
        self.assertIn('"super.reply.go.ph"', script)
        self.assertIn('ACTIONS.call("/api/send", {task: entry.item.task, kind: "answer"', script)  # the words go to that task as the reply box always sent them

    def test_the_question_box_is_still_only_for_a_question(self) -> None:
        self.assertIn('const SAYS = (item) => Boolean(item) && item.why === "question";', source("super.js"))


class HeldCallTests(unittest.TestCase):
    def test_do_not_approve_posts_the_dismiss_the_task_page_posts_with_the_reason(self) -> None:  # change 2
        script = source("super.js")
        call = body_of(script, "function callRow(item, one)")
        self.assertIn('t("desk.outbox.dismiss")', call)
        self.assertIn('ACTIONS.call("/api/act", {action: "dismiss action", task: item.task, step: "act", code, reason: kind, note}, {act: "dismiss", key: code})', call)
        self.assertIn('INTENT.collapse(node, item.task, "dismiss", code)', call)
        for kind in ("later", "command", "other_way"):  # the three chips are reasons the server takes (core/outbox.py REASONS)
            self.assertIn(f'["{kind}", "super.call.no.', script)
        from core import outbox

        self.assertTrue({"later", "command", "other_way"} <= set(outbox.REASONS))
        self.assertIn('const NO_LINE = ["command", "other_way"];', script)  # the two reasons that take a line, as `outbox.LINE_REASONS`
        self.assertEqual(set(outbox.LINE_REASONS), {"command", "other_way"})
        self.assertIn('words && !NO_LINE.includes(open.kind) ? "other_way"', call)  # a line with no reason is not dropped by the server
        self.assertIn("Confirm", ' '.join(v for k, v in tables()[0].items() if k == "super.call.no.go"))

    def test_the_row_shows_what_the_call_does_and_not_the_code_or_the_command_before_view(self) -> None:  # 1.9.4 (D6)
        call = body_of(source("super.js"), "function callRow(item, one)")
        self.assertNotIn("sa-chip", call)  # the code chip is gone: the code is in View, as on the task page's card
        self.assertNotIn("sa-cmd", call)
        self.assertNotIn("one.command || \"\"", call.split('const node = h("div", {class: "sa-call"')[1].split("sa-callgo")[0])  # the raw command is not drawn in the head of the row
        head = call.split('const node = h("div", {class: "sa-call"')[1].split("sa-callgo")[0]
        self.assertIn("sa-ctitle", head)  # what the call does
        self.assertIn("sa-sys", head)  # and where
        self.assertIn('SERVE.post("/api/super/preview", {task: item.task, kind: "call", code})', call)  # View is how the code reaches the person
        self.assertNotIn("super.call.cmd.tip", source("super.js"))

    def test_a_wrong_code_marks_the_box_and_the_press_is_checked_before_it_is_held(self) -> None:  # 1.9.4 (D7)
        call = body_of(source("super.js"), "function callRow(item, one)")
        self.assertIn('input.classList.toggle("wrong"', call)
        actions = source("actions.js")
        self.assertIn('Object.assign({}, call.body, {step: "check"})', actions)  # asked first, so no stamp is drawn for a wrong code
        self.assertIn('call.path === API + "batch"', actions)
        self.assertIn('Boolean(error.data && error.data.wrong)', source("desk.js"))
        self.assertIn('Boolean(error.data && error.data.wrong)', source("batch.js"))

    def test_none_chosen_is_fine_and_the_row_keeps_its_state_when_the_card_is_drawn_again(self) -> None:
        call = body_of(source("super.js"), "function callRow(item, one)")
        self.assertIn('open.kind || ""', call)
        self.assertIn("const NOWAY = new Map();", source("super.js"))
        self.assertIn("paintNo();", call)


class AutorunTests(unittest.TestCase):
    def test_the_start_button_opens_the_boards_own_start_form(self) -> None:  # change 3
        script = source("super.js")
        self.assertIn('if (one.action === "autorun on") { nodes.push(autorunStart(row, one)); continue; }', script)
        self.assertIn("button.addEventListener(\"click\", () => SERVE.act(button, row, one));", body_of(script, "function autorunStart(row, one)"))
        self.assertIn('if (item.action === "autorun on") return AUTORUN.start(row, item.preset);', source("serve.js"))  # what SERVE.act does with it

    def test_only_a_stopped_autorun_card_offers_start(self) -> None:
        actions = [{"action": "autorun on", "command": ""}, {"action": "approve-plan", "command": "x"}, {"action": "close", "command": ""}]
        found = superview.build(result(row("job-a", "autorun", 40, actions=actions), row("job-b", "plan", 30, actions=actions)))
        by = {item["task"]: [one["action"] for one in item["actions"]] for item in found["items"]}
        self.assertEqual(by["job-a"], ["autorun on", "approve-plan"])  # the row decides the order; approve-plan is in ANSWERS
        self.assertEqual(by["job-b"], ["approve-plan"])


class ErrorTests(unittest.TestCase):
    def test_an_error_that_cannot_be_resumed_keeps_retry_off_and_offers_go_on_in_a_new_chat(self) -> None:  # change 4
        script = source("super.js")
        errors = body_of(script, "function errorButtons(item)")
        self.assertIn("if (item.resumable === false) retry.disabled = true;", errors)
        self.assertIn('goOnButton(item.task, "sa-goon")', errors)
        self.assertIn("function chatGoOn(name)", source("common.js"))  # the task page's own call
        self.assertIn('DOCK.start("harness-my-task"', source("common.js"))
        self.assertIn("chatGoOn(desk.name)", source("desk.js"))
        en, _ = tables()
        self.assertNotIn("Open the task", en["super.retry.no"])


class PreviewTests(PreviewCase):
    def test_full_gives_the_whole_plan_and_requirement_text_as_written(self) -> None:  # change 5, server
        text = "# Plan\n\n" + "\n".join(f"{n}. step {n} " + "x" * 200 for n in range(1, 40)) + "\n"
        self.write_plan(text)
        found = self.look({"task": TASK, "kind": "plan", "full": True})
        self.assertEqual((found["ok"], found["text"], found["cut"], found["lines"]), (True, text, False, len(text.splitlines())))
        self.assertGreater(len(text.splitlines()), 12)  # more than the short look shows
        short = self.look({"task": TASK, "kind": "plan"})
        self.assertEqual(len(short["lines"]), 12)
        (self.root / TASK / "REQ.md").write_text("## What to do\n\n- one\n\n## Done when\n\n- two\n", encoding="utf-8")
        found = self.look({"task": TASK, "kind": "req", "full": True})
        self.assertEqual((found["ok"], found["lines"], "- two" in found["text"]), (True, 7, True))

    def test_a_huge_file_is_cut_at_a_line_end_and_says_so(self) -> None:
        line = "y" * 99 + "\n"
        self.write_plan(line * (superpreview.MAX_FULL_BYTES // 100 + 500))
        found = self.look({"task": TASK, "kind": "plan", "full": True})
        self.assertTrue(found["cut"])
        self.assertLessEqual(len(found["text"].encode("utf-8")), superpreview.MAX_FULL_BYTES)
        self.assertTrue(found["text"].endswith("y" * 99))

    def test_full_is_only_for_plan_and_req_and_a_missing_file_is_missing(self) -> None:
        self.assertEqual(self.look({"task": TASK, "kind": "call", "full": True, "code": "ZZZ"}), {"ok": False, "why": "missing"})
        self.assertEqual(self.look({"task": TASK, "kind": "changes", "full": True}).get("full"), None)
        self.write_plan("   \n")
        self.assertEqual(self.look({"task": TASK, "kind": "plan", "full": True}), {"ok": False, "why": "missing"})
        self.assertEqual(self.look({"task": "no-such-task", "kind": "plan", "full": True}), {"ok": False, "why": "unknown"})
        self.write_plan("1. a step\n")
        self.assertNotIn("text", self.look({"task": TASK, "kind": "plan", "full": "yes"}))  # only `true` asks for the whole text

    def test_the_page_opens_a_window_with_the_text_and_the_cards_own_approve_buttons(self) -> None:  # change 5, page
        script = source("super.js")
        read = body_of(script, "function readAll(item, kind, button)")
        self.assertIn('SERVE.post("/api/super/preview", {task: item.task, kind, full: true})', read)
        self.assertIn('const READ_ALL = ["confirm-req", "approve-plan"];', script)
        self.assertIn("actionButton(row, one)", read)
        self.assertIn('view.box.classList.add("wide")', read)
        self.assertIn('t("super.preview.all", {n: result.total || 0})', script)
        self.assertIn(".sa-pvfull{", source("super.css"))
        self.assertIn("white-space:pre-wrap", source("super.css"))


class AskingTests(unittest.TestCase):
    def test_the_card_keeps_stop_and_open_task_and_the_comments_are_true(self) -> None:  # change 6
        script = source("super.js")
        self.assertIn('if (item.why === "asking") nodes.push(...askStop(item));', script)
        self.assertIn("function askStop(item)", script)
        self.assertNotIn("answered in VS Code", script)
        self.assertNotIn("answered in VS Code", source("workbench.js"))
        self.assertIn('out.push(h("div", {class: "sa-vs"}', script)


class ActAllTests(unittest.TestCase):
    def test_do_all_is_never_close(self) -> None:  # change 7
        script = source("super.js")
        found = re.search(r"const ACT_ALL = (\[[^\]]*\]);", script)
        self.assertIsNotNone(found)
        names = json.loads(found.group(1))
        self.assertNotIn("close", names)
        self.assertEqual(names, ["archive", "pause", "resume", "review set"])


class ProposalCardTests(unittest.TestCase):
    def test_a_pick_proposal_draws_nothing_in_the_card_and_the_css_workaround_is_gone(self) -> None:  # change 8
        script = source("super.js")
        self.assertIn('if (one && one.kind === "pick") return null;', body_of(script, "function actRow(state, one, at)"))
        self.assertIn(".map((one, at) => actRow(state, one, at)).filter(Boolean)", script)
        self.assertIn('!message.proposals.some((one) => one && one.kind !== "pick")) return null;', script)
        self.assertNotIn(":has(", source("superfeed.css"))
        self.assertIn(".sf-pick{", source("superfeed.css"))  # the buttons stay

    def test_a_save_report_card_posts_the_report_call_and_shows_the_file(self) -> None:  # change 9
        script = source("super.js")
        row_text = body_of(script, "function actRow(state, one, at)")
        self.assertIn('one.action === "save report"', row_text)
        self.assertIn('ACTIONS.call("/api/report/save", {task: one.task}, {act: "report"})', row_text)
        self.assertIn(".file", row_text)
        self.assertIn('state.files.get(at)', row_text)
        self.assertIn('class: "sa-actfile"', body_of(script, "const doneRow = "))  # 2026-12-08: the done line (a green check and what happened) shows the file
        self.assertIn('"/api/report/save"', source("actions.js") + script)


class RegistryTests(unittest.TestCase):
    def test_this_file_is_registered_next_to_the_other_super_tests(self) -> None:
        text = REGISTRY.read_text(encoding="utf-8")
        self.assertIn(".harness/tests/test_supercards.py", text)
        self.assertEqual(text.count(".harness/tests/test_supercards.py"), 1)


if __name__ == "__main__":
    unittest.main()


class PressedByTheBoardTests(unittest.TestCase):
    """Real run 2026-11-29: the board had pressed all three items, and the proposal card under the answer still said "Nothing happens until you press" with live buttons."""

    def test_an_item_the_board_pressed_has_no_row_and_a_card_with_none_left_is_hidden(self) -> None:
        page = (WEB / "super.js").read_text(encoding="utf-8")
        self.assertIn('if (one && one.auto === "do") return null;', page)
        self.assertIn("state.box.hidden = !rows.length;", page)
        self.assertIn('one.auto !== "do" && ACT_ALL.includes(one.action)', page)
        self.assertIn(".sa-act[hidden]{display:none}", (WEB / "super.css").read_text(encoding="utf-8"))


class ReportBubbleTests(unittest.TestCase):
    def test_the_report_button_draws_one_bubble_of_the_person(self) -> None:
        page = (WEB / "super.js").read_text(encoding="utf-8")
        self.assertIn('kind === "report" ? REPORT_ASKED', page)  # the bubble the button drew is matched with the server's "Progress report" line (real run 2026-11-29: two bubbles)
        self.assertIn("pendingYou.indexOf(asked(message.kind) || message.text)", page)


class ScenarioBenchFixTests(unittest.TestCase):
    """Scenario bench 2026-11-29: F1 a plan card stayed locked 30-40 s after the agent stopped; F2 no in-progress mark on the Super page while the board pressed."""

    def test_card_buttons_follow_the_rows_at_once_and_the_workbench_avatars_get_the_mark(self) -> None:
        page = (WEB / "super.js").read_text(encoding="utf-8")
        self.assertIn("if (typeof cardsFollow === \"function\") cardsFollow();", page)
        self.assertIn("function markBusy()", page)
        self.assertIn("drawTeam(mates, served);\n      markBusy();", page)
        self.assertIn("applyMood(); markBusy();", page)
        self.assertIn(".sa-mini,.sa-blr{position:relative}", (WEB / "super.css").read_text(encoding="utf-8"))


class QueuedAtOnceTests(unittest.TestCase):
    """GOAL item 9, measured on a slow copy (2026-11-29): the queued bubble came 708 ms after the keypress, after the server's answer. It is drawn at the keypress now."""

    def test_the_queued_bubble_is_drawn_before_the_server_answers_and_is_rebound(self) -> None:
        page = (WEB / "super.js").read_text(encoding="utf-8")
        ask = page.split("async function ask(body, text) {", 1)[1].split("\n    }\n", 1)[0]
        self.assertLess(ask.index("SUPERFEED.queued({id: local"), ask.index('SERVE.call("/api/super/ask"'))
        self.assertIn("SUPERFEED.rebind(local, result.id)", ask)
        self.assertIn("SUPERFEED.unlocal(local)", ask)
        feed = (WEB / "superfeed.js").read_text(encoding="utf-8")
        self.assertIn("function rebind(local, id)", feed)
        self.assertIn("{id: entry.id}", feed)  # the undo uses the server's id once it is known


class LateCardTests(unittest.TestCase):
    """1.9.18 (work PC, 2026-12-08): the talk carries the running turn as it grows, and a proposal block still being written gives no proposals. An answer first drawn then
    kept its prose and never got its card until a reload (lab: .claude/loops/2026-12-08-super-new-card/test/race.py, before and after)."""

    def test_a_seen_answer_is_drawn_again_when_its_text_or_its_card_comes_later(self) -> None:
        page = (WEB / "super.js").read_text(encoding="utf-8")
        merge = page.split("function mergeTalk(list) {", 1)[1].split("\n    }\n", 1)[0]
        seen = merge.split("seenTalk.has(message.id)) {", 1)[1].split("continue; }", 1)[0]
        self.assertIn('if (message.role !== "you") agentRefresh(message);', seen)
        refresh = body_of(page, "function agentRefresh(message) {")
        self.assertIn("entry.text.replaceWith(text)", refresh)  # the text grows
        self.assertIn("if (!ACT.has(message.id))", refresh)  # a card that was not drawn yet is drawn now, once
        self.assertIn("entry.text.after(card)", refresh)
        self.assertIn("AGENT.set(message.id", body_of(page, "function addAgent(message) {"))

    def test_a_block_still_written_gives_no_proposals_and_the_closed_one_does(self) -> None:
        from modules.task import superact
        full = 'Confirm it in the card.\n<harness-proposals>\n[{"kind": "new", "name": "a-b", "text": "x"}]\n</harness-proposals>'
        self.assertEqual(superact.split(full[:full.index('"name"')]), ("Confirm it in the card.", None))
        self.assertEqual(superact.split(full)[1], [{"kind": "new", "name": "a-b", "text": "x"}])
