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
    NEW = ("super.reply.go.ph", "super.expand", "super.expand.close", "super.expand.label", "super.autorun.start", "super.autorun.start.tip",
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
        self.assertNotIn("sa-replybtn", script)  # no Reply on a card (Super talks with the person only); Expand opens the agent's last turn in the card
        self.assertIn('entry.answer = WORDS(entry.item) && !entry.done && !needsChat(rowFor(entry.item.task), "answer") ? h("button", {type: "button", class: "act sa-answer" + (lead ? "" : " hot"), "aria-expanded": "false"}, t("super.reply.open"))', script)  # 1.9.27: a button on a card whose task waits for words opens the card's reply box; 1.9.29: named Reply… (a question card had two Answer…), white only where the card has no other white button
        self.assertIn('const INSTEAD = (item) => Boolean(item) && ["req", "plan", "promote", "accept", "review", "recover"].includes(item.why);', script)  # 1.9.29: a requirement, plan, write-back or delivery that waits takes words too ("change this first"); not a held call, whose turn still runs
        self.assertIn("const WORDS = (item) => REPLIES(item) || SAYS(item) || INSTEAD(item);", script)
        self.assertIn('const words = entry.expand ? "" : picked.split', script)  # 1.9.29: a card with Expand does not say the agent's words a second time under its line
        self.assertIn("if (!entry.replyNode) entry.replyNode = replyBox(entry);", script)  # one box per card: what is typed stays when the card is drawn again
        self.assertIn('entry.expand = entry.item.task ? h("button", {type: "button", class: "act sa-expand"}) : null;', script)
        self.assertIn('src: taskUrl(task) + "?embed=1&part=round"', script)  # the task page's own drawing of the round, in a frame: nothing of Live is drawn by super.js
        self.assertIn('root.classList.add("embed-round")', source("theme.js"))
        self.assertIn("html.embed-round .tk-hdr,", source("desk.css"))
        self.assertNotIn("function openOne(entry)", script)  # the 1:1 pane is gone: a task's avatar and name open its page
        self.assertIn("(REPLIES(item) || SAYS(item)) ? known.get(item.id) : null", script)  # the pop-out too
        self.assertIn('"super.reply.go.ph"', script)
        self.assertIn('ACTIONS.call("/api/send", {task: entry.item.task, kind: "answer"', script)  # the words go to that task as the reply box always sent them

    def test_the_question_box_is_still_only_for_a_question(self) -> None:
        self.assertIn('const SAYS = (item) => Boolean(item) && item.why === "question";', source("super.js"))


class HeldCallTests(unittest.TestCase):
    def test_the_row_of_a_held_call_is_the_task_pages_own(self) -> None:  # one approval card (callview.js `goRow`), on the task page and here
        script, shared = source("super.js"), source("callview.js")
        call = body_of(script, "function callRow(item, one)")
        self.assertIn("CALLVIEW.goRow({", call)
        self.assertIn("CALLVIEW.callFacts(one)", call)  # what, system, environment: the task page's line
        self.assertIn("CALLVIEW.peek(one)", call)  # the command, cut to a line (the whole of it is in View)
        self.assertIn('SERVE.post("/api/super/preview", {task: item.task, kind: "call", code})', call)  # View asks for the call with its files as they are now
        self.assertIn("CALLVIEW.goRow({task: desk.name, item, can,", source("desk.js"))
        for own in ("NOWAY", "NO_REASONS", "NO_LINE", "sa-callgo", "sa-ctitle", "sa-norow", "sa-nochip", "super.call.no.", "super.call.viewed", 'action: "dismiss action"', 'action: "approve-action", task: item.task'):
            self.assertNotIn(own, call, own)
        self.assertNotIn("const NOWAY", script)
        self.assertIn('ACTIONS.call("/api/act", {action: "dismiss action", task, step: "act", code, reason, note: note || ""}, {act: "dismiss", key: code})', shared)
        self.assertIn('INTENT.collapse(card(), task, "dismiss", code)', shared)
        self.assertIn('input.classList.toggle("wrong", Boolean(error && error.data && error.data.wrong))', shared)  # 1.9.4 (D7): a wrong code marks the box
        self.assertIn("const CALLKEEP = {", script)  # what the person did on a row stays when the card is drawn again
        en, zh = tables()
        for key in en:
            self.assertFalse(key.startswith("super.call.no.") or key == "super.call.viewed", key)
        self.assertEqual(set(en) ^ set(zh), set())
        from core import outbox

        found = re.search(r'const REASONS = (\[[^\]]*\]), LINE_REASONS = (\[[^\]]*\]);', shared)
        self.assertEqual(json.loads(found.group(1)), list(outbox.REASONS))
        self.assertEqual(set(json.loads(found.group(2))), set(outbox.LINE_REASONS))

    def test_a_card_with_no_call_listed_sends_the_person_to_the_task_page(self) -> None:
        script = source("super.js")
        self.assertIn('calls.length ? calls.map((call) => callRow(item, call)) : [taskLink(item.task, t("super.open"), "act hot")]', script)  # never the board's generic "Approve a call" form
        self.assertIn('} else if (one.action === "approve-action") {', body_of(script, "function actRow(state, one, at)"))

    def test_a_wrong_code_is_checked_before_the_press_is_held(self) -> None:  # 1.9.4 (D7)
        actions = source("actions.js")
        self.assertIn('Object.assign({}, call.body, {step: "check"})', actions)  # asked first, so no stamp is drawn for a wrong code
        self.assertIn('call.path === API + "batch"', actions)
        self.assertIn('Boolean(error.data && error.data.wrong)', source("batch.js"))


class ProposalCardTests(unittest.TestCase):
    def test_a_pick_proposal_draws_nothing_in_the_card_and_the_css_workaround_is_gone(self) -> None:  # change 8
        script = source("super.js")
        self.assertIn('if (one && one.kind === "pick") return null;', body_of(script, "function actRow(state, one, at)"))
        self.assertIn("const row = actRow(state, one, at), tip = row ? SUPERFEED.cardTip(one) : \"\";", script)  # why the board did not press it is the hover of the row's button
        self.assertNotIn("sf-chip", source("superfeed.js") + source("superfeed.css"))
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
        ask = page.split("async function ask(body, text, relay) {", 1)[1].split("\n    }\n", 1)[0]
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
