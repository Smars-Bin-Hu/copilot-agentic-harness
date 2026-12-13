"""1.9.2 stage 6.1 (the task page): who said it is a face (U7), the model mark, the context ring and its panel (U1, N6), the open-connections mark (U2), a working task with only its heading (U9), the foot of the page
(U10), Back on a first page (U17), and what the report says it ran on (U1).

The pure part of live.js (`FACES`) is run in node with the real file and the real message table; the drawing of the rest is checked in the files (the lab shots are in the goal's test folder)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List

import support  # noqa: F401  (puts the engine on sys.path)
from core import messages
from modules.task import chatsend, taskinsight

WEB = Path(__file__).resolve().parents[1] / "engine" / "modules" / "task" / "web"
REGISTRY = Path(__file__).resolve().parents[1] / "registry.json"
NODE = shutil.which("node")


def source(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


def go_block() -> str:
    """common.js's list of the board's go-on messages and `goWords` (W9-12): live.js's `speaker` uses them."""
    text = source("common.js")
    return text[text.index("// GO-SENT (W9-12)"):text.index("// GO-SENT end")]


def faces_block() -> str:
    text = source("live.js")
    start = text.index("const FACES = (function () {")
    end = text.index("})();", start) + len("})();")
    return go_block() + text[start:end]


PRELUDE = r"""
const assert = require("assert"), fs = require("fs");
const TEXT = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
const t = (key, values) => (Object.prototype.hasOwnProperty.call(TEXT, key) ? TEXT[key] : key).replace(/\{(\w+)\}/g, (w, n) => (values && n in values ? String(values[n]) : w));
const clock = (s) => Math.round(s / 60) + " min";
const h = () => ({});
globalThis.document = {documentElement: {lang: "en"}};
"""


class WordsTests(unittest.TestCase):
    def test_every_key_the_changed_files_name_is_in_both_languages(self) -> None:
        tables = {language: messages.table(language) for language in ("en", "zh")}
        for name in ("desk.js", "live.js", "rounds.js", "shell.js", "task.js"):
            for key in sorted(set(re.findall(r'\bt\("((?:desk|report|ui|super)\.[a-z0-9_.-]+)"[,)]', source(name)))):
                for language in ("en", "zh"):
                    self.assertIn(key, tables[language], f"{name}: {key} ({language})")

    def test_the_kinds_the_page_builds_by_name_have_a_sentence_each(self) -> None:
        for language in ("en", "zh"):
            table = messages.table(language)
            for kind in ("start", "go", "deliver", "compact", "relay", "hook", "agent"):
                self.assertIn("desk.faces.kind." + kind, table)

    def test_the_foot_says_what_it_is(self) -> None:
        table = messages.table("en")
        self.assertEqual(table["desk.footer"], "Last refreshed at {as_of} by Harness Board")
        self.assertIn("by Harness Board", table["desk.footer.checking"])
        self.assertIn("FACES.stampWords(Date.parse(stamp || desk.as_of), undefined, true)", source("desk.js"))  # R4 date words, with the seconds

    def test_no_word_stands_for_a_person_or_the_harness_in_the_feed_or_the_rounds(self) -> None:
        # R1: a face, never a "You" pill. The keys of those words are gone from the tables and from the files.
        for key in ("desk.live.you", "desk.rounds.you", "desk.rounds.agent"):
            self.assertNotIn(key, source("live.js") + source("rounds.js"))
            self.assertNotIn(key, messages.table("en"))
        self.assertNotIn("me-tag", source("live.js") + source("live.css"))

    def test_the_test_is_registered(self) -> None:
        self.assertIn(".harness/tests/test_task_page_faces.py", REGISTRY.read_text(encoding="utf-8"))


@unittest.skipUnless(NODE, "node is not installed")
class FacesTests(unittest.TestCase):
    def run_js(self, body: str, language: str = "en") -> None:
        with tempfile.TemporaryDirectory() as folder:
            words = Path(folder) / "words.json"
            words.write_text(json.dumps(messages.table(language)), encoding="utf-8")
            file = Path(folder) / "check.js"
            file.write_text(PRELUDE + faces_block() + "\n" + body + "\nconsole.log('ok');\n", encoding="utf-8")
            done = subprocess.run([NODE, str(file), str(words)], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)

    def test_the_time_is_said_as_a_person_says_it(self) -> None:
        self.run_js(r"""
const at = (y, m, d, hh, mm, ss) => new Date(y, m - 1, d, hh, mm, ss || 0).getTime(), now = at(2026, 12, 2, 12, 30);
assert.strictEqual(FACES.stampWords(at(2026, 12, 2, 12, 18), now), "12:18");
assert.strictEqual(FACES.stampWords(at(2026, 12, 1, 21, 49), now), "Yesterday 21:49");
assert.strictEqual(FACES.stampWords(at(2026, 11, 29, 20, 27), now), "Sunday 20:27");
assert.strictEqual(FACES.stampWords(at(2026, 11, 26, 8, 5), now), "Thursday 08:05");
assert.strictEqual(FACES.stampWords(at(2026, 11, 24, 9, 10), now), "24 Nov 09:10");
assert.strictEqual(FACES.stampWords(at(2025, 12, 28, 9, 10), now), "28 Dec 2025 09:10");
assert.strictEqual(FACES.stampWords(at(2026, 12, 2, 12, 41, 25), now, true), "12:41:25");  // the foot has the seconds
assert.strictEqual(FACES.stampWords(at(2026, 12, 1, 21, 49, 3), now, true), "Yesterday 21:49:03");
assert.strictEqual(FACES.stampWords(NaN, now), "");
assert.ok(FACES.stampFull(at(2026, 12, 1, 21, 49, 3), now).startsWith("2026-12-01 21:49:03 · "));
assert.strictEqual(FACES.GAP_S, 300);
""")

    def test_a_day_has_a_tag(self) -> None:
        self.run_js(r"""
const today = "2026-12-02";
assert.deepStrictEqual(FACES.dayTag("2026-12-02", today), ["Today", "Wed 2 Dec"]);
assert.deepStrictEqual(FACES.dayTag("2026-12-01", today), ["Yesterday", "Tue 1 Dec"]);
assert.deepStrictEqual(FACES.dayTag("2026-11-30", today), ["Monday", "30 Nov"]);
assert.deepStrictEqual(FACES.dayTag("2026-11-24", today), ["24 Nov", "Tue"]);
assert.deepStrictEqual(FACES.dayTag("2025-12-28", today), ["28 Dec 2025", "Sun"]);
assert.deepStrictEqual(FACES.dayTag("not-a-day", today), ["not-a-day", ""]);
assert.strictEqual(FACES.dayKey(new Date(2026, 11, 2, 23, 59).getTime()), "2026-12-02");
assert.strictEqual(FACES.dayKey(NaN), "");
document.documentElement.lang = "zh-CN";
assert.ok(FACES.dayTag("2026-11-24", today)[0].includes("11月24日"), FACES.dayTag("2026-11-24", today)[0]);
""")

    def test_the_board_s_own_messages_are_told_by_their_fixed_openings(self) -> None:
        self.run_js(r"""
const kind = (text) => FACES.speaker(text).kind, who = (text) => FACES.speaker(text).who;
assert.strictEqual(kind("This task is made from the board. Use the skill harness-my-task to open it now (harness task new). Do it first"), "start");
assert.strictEqual(kind("[ZH] This task is made from the board. Use the skill harness-task-fork to start it"), "start");
assert.strictEqual(kind("Approved: 2D89DF. Run the exact command now, in this chat. A command you have already run since is not run again."), "go");
assert.strictEqual(kind("Requirement confirmed (REQ.md). Go on."), "go");
assert.strictEqual(kind("Plan approved (PLAN.md). Go on with TODO.md."), "go");
assert.strictEqual(kind("The checks are decided. Go on."), "go");
assert.strictEqual(kind("I opened walk-dev for this task. Run the same command again now, in this chat."), "go");
assert.strictEqual(kind("This task was delivered before, and the user went on talking in it, so it no longer shows"), "deliver");
assert.strictEqual(kind("/compact"), "compact");
assert.strictEqual(kind("Run this command and report the output:\n\n```\nselect 1\n```"), "relay");
// what the person typed is theirs, whoever wrapped it
for (const text of ["Also: how many rows does load_log have?", "Approved is a word I use", "Plan approved by me, please go on", "This task is the one I want to close"]) assert.strictEqual(who(text), "me", text);
// the reply language's mark is the board's wrapper, not the person's words
assert.strictEqual(FACES.speaker("[ZH] Please also check order_lines.").text, "Please also check order_lines.");
assert.strictEqual(FACES.speaker("[EN] Keep it short").who, "me");
assert.strictEqual(FACES.speaker("[ZH] Approved: x. Run the exact command now").who, "hx");  // wrapped, still the board's
assert.strictEqual(FACES.speaker(undefined).who, "me");
assert.deepStrictEqual(FACES.KINDS, ["start", "go", "deliver", "compact", "relay", "hook", "agent"]);
// 1.9.3: the server's source decides; the opening list is the fallback of an answer with no source
assert.strictEqual(FACES.speaker("Independent checks are on for task x, and this version", "board").who, "hx");
assert.strictEqual(FACES.speaker("Independent checks are on for task x, and this version", "board").kind, "hook");
assert.strictEqual(FACES.speaker("Approved: 2D89DF. Run the exact command now", "board").kind, "go");  // a kind the list knows keeps its mark
assert.strictEqual(FACES.speaker("Check the review package .workspace/a/REVIEW/round-1", "agent").who, "ag");
assert.strictEqual(FACES.speaker("Plan approved (PLAN.md). Go on with TODO.md.", "person").who, "me");  // the server said so: the person's own words
assert.strictEqual(FACES.speaker("Plan approved (PLAN.md). Go on with TODO.md.").who, "hx");  // no source: the old list
""")

    def test_the_page_s_go_on_messages_are_the_ones_chatsend_sends(self) -> None:
        """W9-12: the page keeps one list of the go-on messages (common.js GO_SENT); it must be what chatsend.py sends, or the page stops knowing them."""
        sent = {**chatsend.TEMPLATES, **chatsend.PLAIN}
        self.assertEqual(set(sent), set(chatsend.GO))
        self.run_js("assert.deepStrictEqual(GO_SENT, %s);" % json.dumps(sent))

    def test_a_go_on_message_of_the_board_is_shown_in_the_page_s_language_and_kept_as_sent(self) -> None:
        sent = {**chatsend.TEMPLATES, **chatsend.PLAIN}
        for language in ("en", "zh"):
            table = messages.table(language)
            cases = []
            for why, template in sent.items():
                words = table["desk.faces.go." + why[3:]]
                self.assertTrue(words, (language, why))
                if language == "en":
                    self.assertEqual(words, template, why)  # the English page has the words as sent: nothing is translated
                notes = chatsend.compose(template, language, ["look at order_lines too"])  # what the board sends: the [ZH] mark, the template, the person's notes
                cases.append({"why": why, "plain": template, "notes": notes, "board": chatsend.compose(template, "en", []), "words": words,
                              "rest": notes.split(template, 1)[1]})
            self.run_js(r"""
const cases = %s, zh = %s;
for (const one of cases) {
  for (const [text, source] of [[one.plain, undefined], [one.plain, "board"], [one.board, "board"], [one.notes, undefined], [one.notes, "board"]]) {
    const found = FACES.speaker(text, source);
    assert.strictEqual(found.who, "hx", text);
    assert.strictEqual(found.kind, "go", text);
    if (zh) {
      assert.strictEqual(found.shown, one.words + (text === one.notes ? one.rest : ""), text);  // the person's notes stay as written
      assert.strictEqual(found.text, text.replace(/^\[ZH\] /, ""), text);  // the text as sent, for the hover
    } else assert.strictEqual(found.shown, undefined, text);
  }
  assert.strictEqual(FACES.speaker(one.plain, "person").shown, undefined);  // the person's own words are never translated
  assert.strictEqual(FACES.speaker(one.plain, "super").shown, undefined);
  assert.strictEqual(goWords(one.plain), zh ? one.words : "");
}
// only looks like one: the same opening, other words; the template with more on the same line; a quote of it
for (const text of ["Plan approved (PLAN.md). Go on with the other plan.", "Requirement confirmed (REQ.md). Go on. And check the index.", "The checks are decided. Go on.Now", "Note: Requirement confirmed (REQ.md). Go on."]) {
  assert.strictEqual(FACES.speaker(text).shown, undefined, text);
  assert.strictEqual(goWords(text), "", text);
}
assert.strictEqual(FACES.speaker("Plan approved (PLAN.md). Go on with the other plan.").kind, "go");  // still the board's, by its first sentence, as before
assert.strictEqual(FACES.speaker("Note: Requirement confirmed (REQ.md). Go on.").who, "me");
""" % (json.dumps(cases), "true" if language == "zh" else "false"), language)

    def test_every_place_that_shows_a_sent_message_uses_the_page_s_words(self) -> None:
        live, rounds, feed = source("live.js"), source("rounds.js"), source("superfeed.js")
        self.assertIn("said.shown || said.text", live)  # the chat bubble of the Live tab
        self.assertIn('rec.sent ? h("div", {class: "tk-said-t"}, rec.sent) : null', live)  # its hover card has the text as sent
        self.assertIn("shown || found.shown || found.text", rounds)  # a round opened
        self.assertIn("item.shown || said.shown || said.text", rounds)  # the head of an earlier round
        self.assertEqual(rounds.count("title: !"), 2)  # both with the text as sent in the hover
        self.assertIn("const go = goWords(text);", feed)  # the Super feed's "what was sent"
        self.assertIn('h("pre", {title: go ? text : null}', feed)
        for name in ("live.js", "rounds.js", "superfeed.js", "desk.js", "super.js", "chat.js", "reply.js"):
            for template in [*chatsend.TEMPLATES.values(), *chatsend.PLAIN.values()]:
                self.assertNotIn(template.split(". ")[0], source(name), name)  # no copy of the words outside common.js

    def test_the_chinese_openings_of_the_board_are_known_too(self) -> None:
        self.run_js(r"""
assert.strictEqual(FACES.speaker(TEXT_ZH.deliver).kind, "deliver");
assert.strictEqual(FACES.speaker(TEXT_ZH.go).kind, "go");
assert.strictEqual(FACES.speaker(TEXT_ZH.opened).kind, "go");
assert.strictEqual(FACES.speaker("我想知道这个表有多少行").who, "me");
""".replace("TEXT_ZH.deliver", json.dumps(messages.table("zh")["task.redeliver"].replace("{command}", "harness").replace("{name}", "x"))).replace("TEXT_ZH.go", json.dumps(messages.table("zh")["desk.outbox.tell.body"].replace("{calls}", "x"))).replace("TEXT_ZH.opened", json.dumps(messages.table("zh")["desk.outbox.opened.body"].replace("{names}", "walk-dev"))))


class RanTests(unittest.TestCase):
    """taskinsight.ran_of: what a task ran on, from the prompts of a report. Nothing is guessed."""

    @staticmethod
    def entry(n: int, runs: List[Dict[str, Any]], aiu: Any = None, tokens: Any = None, window: Any = None, compact: bool = False, limit: Any = None, models: Any = None) -> Dict[str, Any]:
        return {"n": n, "model_calls": {"runs": runs, "calls": sum(run["calls"] for run in runs), "more": 0} if runs else None, "aiu": aiu, "context_tokens": tokens, "compact": compact,
                "think": {"window": window} if window else None, "compactions": [{"limit": limit}] if limit else [], "models": models or []}

    def test_each_model_counts_its_prompts_and_credits_and_the_dominant_model_of_a_prompt_wins(self) -> None:
        small = {"model": "claude-haiku-5-5", "effort": "low", "calls": 1, "reasoning_tokens": None}
        big = {"model": "claude-sonnet-5-5", "effort": "high", "calls": 3, "reasoning_tokens": None}
        got = taskinsight.ran_of([self.entry(1, [small], aiu=2.1), self.entry(2, [small, big], aiu=20.0), self.entry(3, [big], aiu=16.9)])
        self.assertEqual([(item["model"], item["prompts"], item["aiu"]) for item in got["models"]], [("claude-haiku-5-5", 1, None), ("claude-sonnet-5-5", 2, None)])  # the Credits of a model are what its calls cost (add_ran_models), not its prompts'
        calls = [{"who": "main", "model": "claude-haiku-5-5", "aiu": 2.1, "cause": {}, "agent": ""}, {"who": "main", "model": "claude-sonnet-5-5", "aiu": 30.0, "cause": {}, "agent": ""},
                 {"who": "sub", "model": "claude-sonnet-5-5", "aiu": 6.9, "cause": {}, "agent": "a"}]
        taskinsight.add_ran_models(got, taskinsight.credits_of(calls, got, 39.0))
        self.assertEqual([(item["model"], item["prompts"], item["aiu"]) for item in got["models"]], [("claude-haiku-5-5", 1, 2.1), ("claude-sonnet-5-5", 2, 36.9)])
        self.assertEqual(got["latest"], {"model": "claude-sonnet-5-5", "effort": "high"})  # the last run of the newest prompt

    def test_a_compact_is_not_a_prompt_and_a_prompt_with_no_calls_uses_the_model_the_record_names(self) -> None:
        run = {"model": "claude-sonnet-5-5", "effort": "", "calls": 1, "reasoning_tokens": None}
        got = taskinsight.ran_of([self.entry(1, [run]), self.entry(2, [], compact=True, models=["claude-opus-5-5"]), self.entry(3, [], models=["claude-haiku-5-5"], aiu=1.5)])
        self.assertEqual([(item["model"], item["prompts"]) for item in got["models"]], [("claude-sonnet-5-5", 1), ("claude-haiku-5-5", 1)])
        self.assertIsNone(got["models"][0]["aiu"])  # no credits in the record: None, never 0

    def test_the_peak_has_its_share_only_when_a_window_is_known(self) -> None:
        got = taskinsight.ran_of([self.entry(1, [], tokens=100000), self.entry(2, [], tokens=144000, window=200000), self.entry(3, [], tokens=82000)])
        self.assertEqual(got["peak"], {"tokens": 144000, "n": 2, "window": 200000, "percent": 72.0})
        self.assertEqual(got["end"], {"tokens": 82000, "percent": 41.0})
        self.assertEqual(got["window"], 200000)
        none = taskinsight.ran_of([self.entry(1, [], tokens=90000)])
        self.assertEqual(none["peak"], {"tokens": 90000, "n": 1, "window": None, "percent": None})  # the size is shown, the share is not made up
        self.assertEqual(none["end"], {"tokens": 90000, "percent": None})

    def test_the_limit_of_a_compaction_is_a_window_too(self) -> None:
        got = taskinsight.ran_of([self.entry(1, [], tokens=150000, limit=200000)])
        self.assertEqual(got["peak"]["percent"], 75.0)

    def test_nothing_known_is_empty_not_zero(self) -> None:
        self.assertEqual(taskinsight.ran_of([]), {"models": [], "latest": None, "peak": None, "end": None, "window": None})
        self.assertEqual(taskinsight.ran_of([self.entry(1, [])])["models"], [])

    def test_the_brief_of_the_board_carries_the_models_and_the_report_has_the_line(self) -> None:
        ran = {"models": [{"model": "claude-sonnet-5-5", "prompts": 2, "aiu": 4.0}]}
        result = {"totals": {"prompts": 2, "active_s": 1.0, "waiting_s": 0.0, "aiu": 4.0, "premium_requests": None, "reviews": 0, "review_fails": 0, "model_s": None, "tool_s": None, "subagent_s": None, "approval_s": None},
                  "source": "events", "ran": ran}
        self.assertEqual(taskinsight.brief(result)["models"], ran["models"])
        self.assertEqual(taskinsight.brief(dict(result, ran=None))["models"], [])
        self.assertIn('result["ran"] = ran_of(prompts, peak)', (Path(taskinsight.__file__)).read_text(encoding="utf-8"))  # every report of a round has it, not only the whole task


class PageTests(unittest.TestCase):
    def test_the_head_has_the_three_marks_right_of_the_state_word(self) -> None:
        desk = source("desk.js")
        self.assertIn("ui.state.node, ui.model.node, ui.ctx.node, h(\"span\", {class: \"tk-tools\"}", desk)  # 1.9.5: the open-connections mark is a chip of the second layer
        for name in ("function paintModel(", "function paintCtx(", "function paintChips(", "function paintWarn(", "const ctxPanel = ", "function ctxHover(", "function modelHover(", "function togglePop("):
            self.assertIn(name, desk)
        self.assertNotIn("function ctxMark(", desk)  # the context is not on the head only when it fills any more
        self.assertNotIn("function brainMark(", desk)
        # the colours: grey under 50 %, amber from 50 %, red over 70 %
        common = source("common.js")  # 1.9.5: the ring and its colours are one drawing (common.js), the head's and every list row's
        self.assertIn('const ctxClass = (percentNow) => (percentNow > 70 ? "hot" : percentNow >= 50 ? "warm" : "");', common)
        self.assertIn('class: "st-ring" + (percentNow > 70 ? " bad" : percentNow >= 50 ? " warn" : "")', common)

    def test_the_model_is_a_name_people_read_never_a_raw_id(self) -> None:
        desk = source("desk.js")
        self.assertNotIn("function readableModel(", desk)  # 1.9.5 (U-f): one writer, `modelLabel` in common.js (test_modelwords)
        self.assertIn("modelLabel(chat.model, chat.model_name)", desk)

    def test_the_panel_of_the_ring_has_the_two_actions_and_follows_the_optimization(self) -> None:
        desk = source("desk.js")
        self.assertIn("const ctxPanel = () => ctxPanelOf({task: desk.name, chat: view.chat, on: optimizing(), can: canCompact(view.chat)});", desk)  # 1.9.5: the panel is common.js's, the list rows' ring opens the same
        common = source("common.js")
        body = common[common.index("function ctxPanelOf(opts) {"):common.index("// A state is one dot and one word")]
        self.assertIn("compactButtonFor(opts.task, chat, on ? \"\" : \"hot live\")", body)  # primary when Harness cost optimization is off
        self.assertIn("newChatButtonFor(opts.task, chat, on ? \"\" : \"hot live\")", body)
        self.assertIn('t("desk.ctx.auto")', body)  # the one line when it is on
        self.assertIn("aria-disabled", common[common.index("function newChatButtonFor"):common.index("function ctxPanelOf")])  # a disabled button shows no hover; greyed while the chat runs
        self.assertNotIn("items.push(compact, newChatButton(chat));", desk)  # 1.9.5: no longer in the menu of the three dots (Pause, Rename, Close only)

    def test_the_settings_chips_open_this_task_and_on_is_green(self) -> None:
        desk = source("desk.js")  # 1.9.5: the orange open-connections mark and the sliders button became the chips of the head's second layer
        self.assertIn('ui.chips = slot("div", "tk-hchips");', desk)
        self.assertIn('const click = () => openTaskSettings();', desk)
        self.assertIn("const click = () => openSubagents();", desk)
        self.assertIn('{action: "task link", task: desk.name, env: item.ref, runner: "off", step: "act"}', desk)  # the cross of a ticket chip: the route of This task's unlink
        self.assertNotIn("tk-conn", source("desk.css"))
        self.assertIn(".tk-sc.on{border-color:var(--good-line);background:var(--good-bg);color:var(--good)}", source("desk.css"))

    def test_a_working_task_keeps_its_heading_only(self) -> None:
        desk = source("desk.js")
        self.assertIn("if (idle.none) return h(\"div\", null, waitNotes(true));", desk)  # 1.9.5: a task with nothing waiting says nothing: no "Nothing waits for you" heading
        self.assertIn("return {none: true};", desk)
        self.assertNotIn("desk.actions.none", desk)

    def test_back_on_a_first_page_goes_to_the_list(self) -> None:
        desk = source("desk.js")
        self.assertIn("history.state.tb", desk)
        self.assertIn('history.replaceState({tb: "base"}, ""); history.pushState({tb: "task"}, "");', desk)
        self.assertIn('if (event.state && event.state.tb === "base") location.replace("/");', desk)
        self.assertIn("window.top === window", desk)  # not inside the board's frames

    def test_the_bottom_of_the_live_tab_is_a_row_nothing_covers(self) -> None:
        live, css = source("live.js"), source("live.css")
        self.assertIsNone(re.search(r"wb-l(?![a-z])", live + css))  # the sentence of what waits is its hover now, not a bar across the width
        self.assertIn(".lv-waitbar{position:absolute;left:0;right:0;bottom:0;height:0;pointer-events:none}", css)
        self.assertIn(".lv-waitbar>button{pointer-events:auto;position:absolute;bottom:0}", css)
        self.assertIn(".lv-wbwrap{position:sticky;bottom:26px;", css)  # in the row of the reply buttons, not over them
        self.assertIn("latestN.hidden = !fresh;", live)  # the count of new steps
        self.assertIn("@media (max-width:560px){.wb-w{display:none}", css)  # narrow: icons and numbers only

    def test_the_rounds_are_a_time_line(self) -> None:
        js, css = source("rounds.js"), source("rounds.css")
        for part in ("FACES.dayTag(key, today)", "gapNode(prev, rec)", "FACES.GAP_S", '"rd-gap is-" + kind', '"wait" : "idle"', "clockOf(ms)"):
            self.assertIn(part, js)
        for rule in (".rd-day{", ".rd-gap{", ".rd-gap.is-wait", ".rd-dot{", ".rd-row.hx .rd-dot{"):
            self.assertIn(rule, css)
        self.assertIn("finite(Date.parse(item.at))", js)  # a running time needs a start: no "NaN d NaN h"

    def test_a_subagent_call_is_a_card_inside_the_round_that_called_it(self) -> None:
        js, css, live, livecss = source("rounds.js"), source("rounds.css"), source("live.js"), source("live.css")
        for part in ("function subCard(sub, key)", "FACES.agentFace(\"sm\")", "subGroups(subs, subs.map((sub, i) => subCard(sub, n + \"-s\" + i)))", "LIVE.draw(sub.items, sub.turn)",
                     'item.subs ? h("span", {class: "rd-badge"}', "effort: sub.effort", "desk.rounds.sub.none", "LIVE.subCard({"):
            self.assertIn(part, js)
        for rule in (".rd-badge{",):
            self.assertIn(rule, css)
        for part in ("function saCard(opts)", "function saModel(model, effort)", "modelLabel(model, \"\", true)", "function groupSubs(nodes)", "function subReader(box, rec)", "subCard(spec)"):  # 1.9.5: ONE card in Live and in Earlier rounds
            self.assertIn(part, live)
        for rule in (".sc-card{", ".sc-card.sc-fail{", ".sc-mod{", ".sc-in{", ".sa-first::before{"):
            self.assertIn(rule, livecss)
        self.assertNotIn("const PANEL = (function", live)  # no side panel over the page: the card opens where it stands
        self.assertNotIn(".rd-sub{", css)
        for language in ("en", "zh"):  # the short labels are in both languages
            for key in ("desk.rounds.sub.one", "desk.rounds.sub.many", "desk.rounds.sub.none", "desk.live.sa.once", "desk.live.sa.model.none", "desk.live.sa.effort"):
                self.assertIn(key, messages.table(language))
        self.assertNotIn("Task folder", js)  # no row of the list is made for a worker's message: the server nests it

    def test_the_report_head_has_the_model_mark_and_the_context_ring_is_in_its_card(self) -> None:
        # report rebuild: the head keeps the model mark (`modelChip`); the peak ring moved to the Context card's closed row
        task = source("task.js")
        self.assertIn("function modelChip()", task)
        self.assertLess(task.index("modelChip(),\n    ];"), task.index("DATA.now &&"))
        for key in ("report.ran.models", "report.ran.tip", "report.context.ring.tip"):
            self.assertIn('"' + key + '"', task)
            for language in ("en", "zh"):
                self.assertIn(key, messages.table(language))
        self.assertIn("svg.ran-ring{", source("page.css"))  # the report page gives every svg the width of a chart: the ring has its own size


if __name__ == "__main__":
    unittest.main()
