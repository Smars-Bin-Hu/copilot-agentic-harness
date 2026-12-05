"""1.9.2, the rest of stage 6: the Display name that moves once per typed run (U3 fix, IME safe), the one button of a refused new task (F2), the orange triangle and the moon on a list row (U2, P3),
the model written as people read it in the numbers window (U6), Super's earlier days with the faces and the time lines of today's chat (R1, R4), the restart note's hover (F7).
The page code is run in node where it has behaviour (the typed-run logic, the model words, the guard button); the rest is pinned in the source. What the browser does with it was checked on a lab copy with
Playwright, real composition events included (screenshots in the goal's test/6r/)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

import support  # noqa: F401 - puts the engine on the path

from modules.task import judgeguard

WEB = Path(__file__).resolve().parents[1] / "engine" / "modules" / "task" / "web"
CORE = Path(__file__).resolve().parents[1] / "engine" / "core"
NODE = shutil.which("node")


def source(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


def table(lang: str) -> dict:
    return json.loads((CORE / f"messages.{lang}.json").read_text(encoding="utf-8"))


def node(script: str) -> str:
    done = subprocess.run([NODE, "-e", script], capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr + done.stdout
    return done.stdout


# --- the typed run of the Name box, run as the page runs it -------------------------------------------------------------------------------

def name_harness() -> str:
    chat = source("chat.js")
    fixes = chat[chat.index("const NAME_MIN = 3"):chat.index("// R4 (the times of the board)")]
    run = chat[chat.index("    // 1.9.2 (U3 fix)"):chat.index('    name.addEventListener("input", () => nameChanged("input"));')]
    return fixes + r"""
const timers = []; let now = 0;
const setTimeout_ = (f, ms) => { const t = {f, at: now + ms, on: true}; timers.push(t); return t; };
const clearTimeout_ = (t) => { if (t) t.on = false; };
const advance = (ms) => { const end = now + ms; for (;;) { const next = timers.filter((t) => t.on && t.at <= end).sort((a, b) => a.at - b.at)[0]; if (!next) break; now = next.at; next.on = false; next.f(); } now = end; };
const listeners = {};
const name = {value: "", dataset: {}, selectionStart: 0, setSelectionRange() {}, addEventListener(type, fn) { listeners[type] = fn; }};
const display = {value: ""}, text = {value: ""};
const state = {named: false, lastAuto: "", movedTitle: false, run: false, runBase: "", runTimer: 0, composing: false};
const nameUsed = {title: ""}, painted = {n: 0, errs: 0, more: 0};
const openMore = () => { painted.more++; }, showErr = () => { painted.errs++; }, paintName = () => { painted.n++; }, paintMore = () => {}, refresh = () => {};
const t = (key) => key;
const setTimeoutReal = setTimeout, clearTimeoutReal = clearTimeout;
""" + run.replace("setTimeout(", "setTimeout_(").replace("clearTimeout(", "clearTimeout_(") + r"""
name.addEventListener("input", () => nameChanged("input"));
// what the browser does to the box
const fire = (type) => listeners[type] && listeners[type]({});
const type = (chunk) => { fire("beforeinput"); name.value += chunk; fire("input"); };   // a character typed or pasted at the end
const typeAt = (at, chunk) => { fire("beforeinput"); name.value = name.value.slice(0, at) + chunk + name.value.slice(at); fire("input"); };
const describe = (text_) => { text.value = text_; if (!state.named) { name.value = autoName(text.value); state.lastAuto = name.value; } };
"""


@unittest.skipUnless(NODE, "node is not installed")
class TypedRunTests(unittest.TestCase):
    def run_script(self, body: str) -> dict:
        return json.loads(node(name_harness() + "\n" + body + "\nconsole.log(JSON.stringify({name: name.value, display: display.value, named: state.named, auto: state.lastAuto, moves: painted.n}));"))

    def test_chinese_typed_key_by_key_moves_once_when_the_run_ends_and_keeps_exactly_what_was_typed(self) -> None:
        done = self.run_script("""
describe("Reconcile the monthly revenue between finance and sales marts");
for (const ch of "查询月度收入订单") { type(ch); advance(80); }
if (display.value !== "") throw new Error("moved while typing: " + display.value);
advance(500);
""")
        self.assertEqual((done["name"], done["display"], done["named"]), ("reconcile-the-monthly-revenue", "查询月度收入订单", False))

    def test_the_suggested_name_in_the_box_is_never_taken_for_typing_and_never_doubled(self) -> None:
        # the caret at the start, in the middle, or the whole box pasted over: the display name is only what went in
        for how, expect in (("typeAt(0, '查询')", "查询"), ("typeAt(10, '月度')", "月度"), ("fire('beforeinput'); name.value = '订单' + name.value + '重复'; fire('input');", "订单重复")):
            done = self.run_script("describe('Reconcile the monthly revenue between finance and sales marts');\n" + how + "\nadvance(500);")
            self.assertEqual((done["name"], done["display"]), ("reconcile-the-monthly-revenue", expect), how)

    def test_a_composition_is_not_split_and_the_box_is_untouched_until_it_is_committed(self) -> None:
        done = self.run_script("""
describe("Reconcile the monthly revenue between finance and sales marts");
fire("compositionstart");
fire("beforeinput"); name.value += "ni"; fire("input");        // the input method's own letters
advance(2000);                                                  // however long it takes: nothing moves
if (display.value !== "" || !name.value.endsWith("ni")) throw new Error("touched during composition: " + name.value + " | " + display.value);
fire("beforeinput"); name.value = name.value.slice(0, -2) + "你好"; fire("input");
fire("compositionend"); advance(0);
""")
        self.assertEqual((done["name"], done["display"]), ("reconcile-the-monthly-revenue", "你好"))
        self.assertEqual(done["moves"], 1)  # one move for the whole composition

    def test_two_phrases_go_one_after_the_other_into_the_display_name(self) -> None:
        done = self.run_script("""
describe("Reconcile the monthly revenue between finance and sales marts");
for (const phrase of ["你好", "世界"]) { fire("compositionstart"); fire("beforeinput"); name.value += phrase; fire("input"); fire("compositionend"); advance(0); }
""")
        self.assertEqual((done["name"], done["display"], done["moves"]), ("reconcile-the-monthly-revenue", "你好世界", 2))

    def test_leaving_the_box_ends_the_run_at_once(self) -> None:
        done = self.run_script("""
describe("Reconcile the monthly revenue between finance and sales marts");
type("季"); type("度"); fire("blur");
""")
        self.assertEqual((done["name"], done["display"]), ("reconcile-the-monthly-revenue", "季度"))

    def test_a_name_the_person_typed_stays_and_only_the_chinese_goes_to_the_display_name(self) -> None:
        done = self.run_script("""
for (const ch of "orders-dup") type(ch);
type("重"); type("复"); advance(500);
""")
        self.assertEqual((done["name"], done["display"], done["named"]), ("orders-dup", "重复", True))

    def test_ascii_typing_is_fixed_at_once_as_before_and_leaving_the_box_changes_nothing(self) -> None:
        done = self.run_script("""
type("Orders_Dup"); fire("blur");
""")
        self.assertEqual((done["name"], done["display"], done["named"]), ("orders-dup", "", True))

    def test_the_source_has_no_per_key_move_any_more(self) -> None:
        chat = source("chat.js")
        self.assertIn("const RUN_MS = 450;", chat)
        self.assertIn('name.addEventListener("compositionend"', chat)
        self.assertIn('name.addEventListener("blur"', chat)
        self.assertNotIn("raw.split(state.lastAuto).join(\"\")", chat)  # the old way of cutting the suggested name out of what was typed
        self.assertIn("if (state.runTimer) moveRun(); saveNow();", chat)  # closing the form ends a run that is still going


# --- F2: the one button ----------------------------------------------------------------------------------------------------------------

class GuardRowTests(unittest.TestCase):
    def test_every_code_the_server_can_give_has_a_short_line_in_both_languages(self) -> None:
        lobby = source("lobby.js")
        listed = re.search(r"const GUARD_SHORT = \{([^}]*)\}", lobby)
        self.assertTrue(listed)
        codes = set(re.findall(r"(\w+): \"waits\.guard\.short\.\1\"", listed.group(1))) - {"other"}
        self.assertEqual(codes, set(judgeguard.REASONS) | {"nostart"})  # the guard's reasons and the stopped first turn
        for lang in ("en", "zh"):
            words = table(lang)
            for code in sorted(codes | {"other"}):
                self.assertIn("waits.guard.short." + code, words, (lang, code))
                self.assertLess(len(words["waits.guard.short." + code]), 60, (lang, code))  # one short line

    def test_the_row_holds_one_button_and_one_x_and_the_marks_do_not_repeat_them(self) -> None:
        board, lobby = source("board.js"), source("lobby.js")
        self.assertIn("const marks = makingMarks(item, true, true);", board)
        self.assertIn("if (guarded && !ownSlots && typeof ACTIONS", lobby)
        self.assertIn("!ownSlots && typeof SERVE !== \"undefined\" && SERVE.post) { node.append(makingDismiss(item));", lobby)
        self.assertIn("if (mine && item.form && !ownSlots) node.append(makingRetry(item));", lobby)
        self.assertIn('class: "mk-err mk-why", title: item.error || null}, guardWhy(item)', lobby)  # the short line in the row, the whole reason in its hover

    @unittest.skipUnless(NODE, "node is not installed")
    def test_the_button_is_off_at_once_and_a_redrawn_one_is_off_while_the_call_runs(self) -> None:
        lobby = source("lobby.js")
        piece = lobby[lobby.index("const guardBusy = new Set();"):lobby.index("// The marks of a being-created item as one inline node")]
        script = r"""
const t = (key) => key;
let posts = [], ok = null, no = null;
class Btn { constructor(attrs, label) { this.attrs = attrs; this.textContent = label; this.disabled = false; this.fns = {}; } addEventListener(type, fn) { this.fns[type] = fn; } click() { this.fns.click({stopPropagation() {}}); } }
const h = (tag, attrs, label) => new Btn(attrs, label);
const ACTIONS = {call: (path, body) => new Promise((res, rej) => { posts.push({path, body}); ok = res; no = rej; })};
const SERVE = {done() {}, failed(error) { SERVE.last = error; }};
""" + piece + r"""
(async () => {
const item = {name: "orders", guard: "off"};
const first = makingGuard(item);
if (first.textContent !== "desk.guard.turnon") throw new Error("label " + first.textContent);
first.click();
if (!first.disabled || first.textContent !== "board.serve.working") throw new Error("not off at once");
first.click(); if (posts.length !== 1) throw new Error("a second press sent a second call");
const redrawn = makingGuard(item);                                  // the row is drawn again while the call runs
if (!redrawn.disabled) throw new Error("the new button came back on while the call runs");
redrawn.click(); if (posts.length !== 1) throw new Error("the redrawn button sent a second call");
no(new Error("refused")); await new Promise((r) => setImmediate(r));
if (first.disabled || first.textContent !== "desk.guard.turnon") throw new Error("a failed call did not give the button back");
if (makingGuard(item).disabled) throw new Error("a button drawn after the failure is still off");
console.log("ok");
})().catch((e) => { console.error(e); process.exit(1); });
"""
        self.assertIn("ok", node(script))


# --- U2 and P3 on the list row ---------------------------------------------------------------------------------------------------------

class RowMarksTests(unittest.TestCase):
    def test_the_marks_are_after_the_name_and_say_nothing_when_nothing_is_open_or_resting(self) -> None:
        board = source("board.js")
        self.assertIn("return h(\"div\", {class: \"nmw\"}, tick, link, copyIcon(() => row.name, t(\"br.copyname\"), \"br-copyi\"), bell, openMark(row), restMark(row));", board)
        self.assertIn('if (row.status !== "open" || !names.length) return null;', board)
        self.assertIn('if (row.status !== "open" || !row.dormant) return null;', board)
        self.assertIn('uiIcon("db", 14)', board)  # 1.9.5: a green connection mark; the triangle is for warnings only
        self.assertIn('uiIcon("moon", 13)', board)
        css = source("list.css")
        self.assertIn(".br-row .nmw .mk-open{color:var(--good-dot)}", css)  # green: the one colour of "on" (it was orange)
        self.assertIn(".br-row .nmw .mk-open,.br-row .nmw .mk-rest{flex:none;", css)  # the name is cut first: the marks never are

    def test_the_triangle_hover_is_the_u2_words_and_the_moon_hover_says_since_when(self) -> None:
        board = source("board.js")
        self.assertIn('t("ts.env.strip", {names: names.join(", ")}) + "\\n" + t("ts.env.risk.tip")', board)
        self.assertIn('t("br.rest.tip", {at})', board)
        for lang in ("en", "zh"):
            words = table(lang)
            self.assertIn("{at}", words["br.rest.tip"])
            self.assertIn("br.rest.tip.none", words)
        self.assertEqual(table("en")["br.rest.tip"], "Resting since {at}. It wakes on its own.")

    def test_the_state_word_and_the_wait_count_are_not_read_from_the_flag(self) -> None:
        board = source("board.js")
        for needle in ("row.dormant", "dormant_since"):
            for place in re.finditer(re.escape(needle), board):
                line = board[board.rfind("\n", 0, place.start()) + 1:board.find("\n", place.end())]
                self.assertTrue("restMark" in line or "function restMark" in line or "if (row.status" in line or "const at = row.dormant_since" in line, line)


# --- U6: the model as people read it ---------------------------------------------------------------------------------------------------

@unittest.skipUnless(NODE, "node is not installed")
class ModelWordsTests(unittest.TestCase):
    def test_ids_are_written_as_people_read_them(self) -> None:
        board = source("board.js")
        piece = board[board.index("  const MODEL_CAPS"):board.index("  function numbersWindow(start)")]
        script = piece + "\nconsole.log(JSON.stringify(%s.map(modelRead)));" % json.dumps(["sonnet-5.5", "claude-sonnet-5-5", "claude-haiku-4-5", "gpt-5.1-codex", "claude-opus-4-1-20250805", "anthropic/claude-sonnet-5.5", "auto", "", None, "fusion"])
        self.assertEqual(json.loads(node(script)), ["Sonnet 5.5", "Sonnet 5.5", "Haiku 4.5", "GPT 5.1 Codex", "Opus 4.1", "Sonnet 5.5", "Auto", "", "", "Fusion"])

    def test_the_window_uses_it_and_keeps_the_id_in_the_hover(self) -> None:
        self.assertIn('h("span", {class: "nw-tm", title: item.model || null}, modelRead(item.model))', source("board.js"))


# --- Super's earlier days (R1, R4) -----------------------------------------------------------------------------------------------------

class SuperHistoryTests(unittest.TestCase):
    def test_the_two_faces_and_the_time_lines_of_todays_chat(self) -> None:
        hist = source("superhist.js")
        self.assertIn("SUPERFEED.personAvatar()", hist)
        self.assertIn("SUPERFEED.botAvatar()", hist)
        self.assertIn("SUPERFEED.stampDue(before, one.ms)", hist)
        self.assertIn("SUPERFEED.stampWords(one.ms)", hist)
        self.assertIn("SUPERFEED.stampFull(one.ms)", hist)
        self.assertIn('h("div", {class: "sa-ts"', hist)  # the centred grey line today's chat draws
        self.assertNotIn('t("super.name")', hist)  # no "Super agent" word on a message
        self.assertNotIn("sa-when", hist)  # no time on each message
        self.assertNotIn("PET.face", hist)  # no task face drawn as the person or as the super agent
        self.assertIn('getComputedStyle(one.node).display === "none"', hist)  # no time line before a row the layout does not show

    def test_the_time_line_rule_is_the_one_of_the_live_chat(self) -> None:
        feed = source("superfeed.js")
        self.assertIn("const STAMP_GAP_MS = 5 * 60 * 1000;", feed)
        self.assertIn("const stampDue = (before, ms) => !before || ms - before >= STAMP_GAP_MS", feed)


# --- F7: the restart note ---------------------------------------------------------------------------------------------------------------

class RestartNoteTests(unittest.TestCase):
    def test_the_second_line_is_the_hover(self) -> None:
        bar = source("readybar.js")
        restarting = bar[bar.index("function restarting()"):bar.index("function paint()")]
        self.assertIn('title: t("board.ready.restart.sub")', restarting)
        self.assertNotIn('rd-grp', restarting)  # no second line on the surface


if __name__ == "__main__":
    unittest.main()
