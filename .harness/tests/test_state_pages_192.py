"""1.9.2, step 2b (U8 on the pages, F6, F7, U16, U17): every page draws the one state the server decides (`state`, `state_why`, `state_v`, `working_since`) and never works a state out of the chat's status.

The page files are read, and their pure parts are run in node with the page's globals stubbed (the same way as test_c12_fb and test_workbench). What a browser does with them was checked on a lab copy with Playwright
(the U8 sampler and the screenshots are in the goal's test/s2b/)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import support  # noqa: F401 - puts the engine on the path

from modules.task import taskhtml

ENGINE = Path(__file__).resolve().parents[1] / "engine"
WEB = ENGINE / "modules" / "task" / "web"
CORE = ENGINE / "core"
NODE = shutil.which("node")


def source(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


def table(lang: str) -> dict:
    return json.loads((CORE / f"messages.{lang}.json").read_text(encoding="utf-8"))


def between(text: str, start: str, end: str) -> str:
    return text[text.index(start): text.index(end, text.index(start))]


def run_node(script: str) -> subprocess.CompletedProcess:
    with tempfile.TemporaryDirectory() as folder:
        file = Path(folder) / "check.js"
        file.write_text(script, encoding="utf-8")
        return subprocess.run([NODE, str(file)], capture_output=True, text=True, check=False)


# The state part of common.js, with the page's own helpers stubbed (`t` gives the key and its parameters, so a test reads which word was asked for).
COMMON_STUBS = r"""
const assert = require("assert");
const t = (key, params) => key + (params ? JSON.stringify(params) : "");
const stateOf = (row, live) => (row.state === "working" && !live ? "quiet" : row.state || "quiet");
const spinner = () => ({spin: true});
const startingTip = () => "starting tip";
let clockNow = 1000000;
const realNow = Date.now; Date.now = () => clockNow;
const setInterval = () => 0;
let LINK = "stream", META = null;
const STORE = {on: () => true, link: () => LINK, meta: () => META};
"""


def common_state_block() -> str:
    return between(source("common.js"), "// 1.9.2 (U8): ONE state per task.", "// What a task waits for, in the language of the page.")


@unittest.skipUnless(NODE, "node is not installed")
class OneStateTests(unittest.TestCase):
    def run_common(self, body: str) -> None:
        script = COMMON_STUBS + common_state_block() + "\n" + body
        done = run_node(script)
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)

    def test_a_row_says_its_state_its_reason_and_its_one_clock(self) -> None:
        self.run_common(r"""
const base = {name: "a", state_v: 5};
let info = stateInfo(Object.assign({state: "working", state_why: "turn", working_since: "2026-12-02T10:00:00Z"}, base), true);
assert.ok(info.working && !info.starting && !info.stuck);
assert.strictEqual(info.since, Date.parse("2026-12-02T10:00:00Z"));
assert.strictEqual(info.word, "board.state.word.working");
info = stateInfo(Object.assign({state: "working", state_why: "starting", working_since: "2026-12-02T10:00:00Z"}, base), true);
assert.ok(info.working && info.starting && info.word === "board.state.word.working");  // Starting is Working with a turning circle, not another word
info = stateInfo(Object.assign({state: "working", state_why: "stuck", idle_s: 190, working_since: "2026-12-02T10:00:00Z"}, base), true);
assert.ok(info.stuck && info.word === "board.state.word.working");  // stuck is a mark on Working
assert.strictEqual(stuckTip(info), 'board.state.stuck.tip{"n":3}');
info = stateInfo(Object.assign({state: "waiting", state_why: "stopped", working_since: ""}, base), true);
assert.ok(!info.working && isNaN(info.since) && info.word === "board.state.word.waiting");
info = stateInfo(Object.assign({state: "working", state_why: "turn", working_since: "2026-12-02T10:00:00Z"}, base), false);
assert.strictEqual(info.state, "quiet");  // a page that is not kept fresh cannot say working
""")

    def test_every_state_has_one_word_and_it_is_the_same_word_everywhere(self) -> None:
        self.run_common(r"""
for (const state of ["working", "waiting", "error", "paused", "quiet", "unheld", "closed", "new", "broken"]) assert.strictEqual(stateWord(state), "board.state.word." + state);
assert.strictEqual(stateWord("nothing"), "board.state.word.quiet");
// the reasons are small second words; stopped has none (the word Waits is enough), a go-* mark is "Go on"
assert.strictEqual(whyWord("stopped"), "");
for (const why of ["go-req", "go-plan", "go-promote", "go-recover", "go-review"]) assert.strictEqual(whyWord(why), "super.why.go");
assert.strictEqual(whyWord("question"), "super.why.question");
""")

    def test_a_page_never_paints_a_lower_state_version_than_it_saw(self) -> None:
        self.run_common(r"""
const mk = (v, state, extra) => Object.assign({name: "a", state, state_why: state === "working" ? "turn" : "stopped", state_v: v, working_since: "", waiting_why: "", waited_s: 0}, extra || {});
const first = mk(10, "waiting", {waiting_why: "accept", waited_s: 7});
assert.strictEqual(STATEV.take(first), first);                   // the first row seen is drawn as it is
const newer = mk(12, "working", {working_since: "2026-12-02T10:00:00Z"});
assert.strictEqual(STATEV.take(newer), newer);
const late = mk(11, "waiting", {waiting_why: "accept", waited_s: 9});  // a row that was built before `newer` and comes after it
const shown = STATEV.take(late);
assert.notStrictEqual(shown, late);
assert.strictEqual(shown.state, "working"); assert.strictEqual(shown.state_v, 12); assert.strictEqual(shown.working_since, "2026-12-02T10:00:00Z");
assert.strictEqual(shown.waiting_why, "");                        // the waiting fields travel with the state
assert.strictEqual(STATEV.take(late), shown);                     // one copy for one row: a list that compares rows by identity still can
assert.strictEqual(STATEV.seen("a"), 12);
const same = mk(12, "working", {working_since: "2026-12-02T10:00:00Z", idle_s: 3});
assert.strictEqual(STATEV.take(same), same);                      // the same version is drawn (its clocks may be newer)
const other = Object.assign(mk(3, "quiet"), {name: "b"});
assert.strictEqual(STATEV.take(other), other);                    // versions are compared inside one task only
const plain = {name: "c", state: "quiet"};
assert.strictEqual(STATEV.take(plain), plain);                    // a row with no version (a saved page, an older board) is drawn as it is
""")

    def test_a_live_link_that_is_down_for_ten_seconds_makes_the_state_stale_and_a_slow_answer_does_not(self) -> None:
        self.run_common(r"""
assert.strictEqual(STALE.age(), 0);                               // the stream is up
LINK = "down";
assert.strictEqual(STALE.age(), 0);                               // down, but not for 10 s yet
clockNow += 9000;
assert.strictEqual(STALE.age(), 0);
clockNow += 2000;
assert.ok(STALE.age() >= 11);
META = {extra: {as_of: new Date(clockNow - 25000).toISOString()}};
assert.ok(STALE.age() >= 25);                                     // the age of the state shown is counted from the snapshot's as_of when that is older
LINK = "stream";
assert.strictEqual(STALE.age(), 0);                               // the stream is back: fresh at once
""")

    def test_the_tag_of_a_state_is_its_one_word_with_the_reason_in_the_hover(self) -> None:
        text = source("common.js")
        tag = between(text, "function confirmedTag(row, live) {", "const card = (title")
        self.assertIn("info.word", tag)
        self.assertNotIn("waitText(row), \"hot long\"", tag)  # the long sentence is the hover, never the word
        self.assertNotIn('t("board.state.working")', tag)


@unittest.skipUnless(NODE, "node is not installed")
class ListWordTests(unittest.TestCase):
    def run_list(self, body: str) -> None:
        board = between(source("board.js"), "  function wordOf(row) {", "  // --- the list: what is shown, in which order")
        script = COMMON_STUBS + common_state_block() + r"""
const live = true;
const whenCalls = [];
const clock = (s) => "clock" + Math.round(s), when = (x) => String(x), timeWords = (x) => String(x), timeSpan = (x) => String(x);
const waitText = (row) => "wait:" + row.waiting_why, waitTip = () => "", errorWords = () => "error words";
const heldCall = (row) => Boolean(row && row.status === "open" && row.state === "waiting" && (["confirm", "outbox"].includes(row.waiting_why) || row.held_calls > 0) && !row.promoted_wait);  // common.js (1.9.5, step 12b)
""" + board + "\n" + body
        done = run_node(script)
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)

    def test_the_list_word_is_the_state_word_with_marks_for_starting_stuck_and_the_reason_in_the_hover(self) -> None:
        self.run_list(r"""
const row = (extra) => Object.assign({name: "a", status: "open", state: "working", state_why: "turn", state_v: 1, working_since: new Date(clockNow - 5000).toISOString()}, extra);
let w = wordOf(row({}));
assert.deepStrictEqual(w.slice(0, 2), ["working", "board.state.word.working"]);
assert.ok(w[2].includes('board.status.run{"time":"clock5"}'));        // the run clock in the hover is the one clock: working_since
w = wordOf(row({state_why: "starting", starting: {what: "send", since: "x", late: false}}));
assert.deepStrictEqual([w[0], w[1], w[3]], ["working", "board.state.word.working", "spin"]);
w = wordOf(row({state_why: "stuck", idle_s: 125}));
assert.deepStrictEqual([w[1], w[3]], ["board.state.word.working", "stuck"]);
assert.ok(w[2].startsWith('board.state.stuck.tip{"n":2}'));
w = wordOf(row({state: "waiting", state_why: "go-plan", waiting_why: "go-plan", working_since: ""}));
assert.deepStrictEqual(w.slice(0, 2), ["waits", "board.state.word.waiting"]);  // a go-* mark waits for the person, as Super says
assert.ok(w[2].includes("super.why.go"));
w = wordOf(row({state: "waiting", state_why: "stopped", waiting_why: "stopped", working_since: ""}));
assert.strictEqual(w[1], "board.state.word.waiting");                           // stopped: the same word as the Super card (F6)
w = wordOf(row({state: "paused", state_why: "paused", working_since: "", paused_since: "2026-12-02T09:00:00Z"}));
assert.strictEqual(w[1], "board.state.word.paused");
w = wordOf(row({state: "unheld", state_why: "no-session", working_since: ""}));
assert.strictEqual(w[1], "board.state.word.unheld");
w = wordOf(row({state: "closed", status: "closed", working_since: ""}));
assert.deepStrictEqual(w.slice(0, 2), ["done", "board.state.word.closed"]);
""")

    def test_the_list_takes_its_zone_and_pose_from_the_state_not_from_the_starting_mark(self) -> None:
        board = source("board.js")
        zone = between(board, "  function zoneOf(row) {", "  // The pose of the robot")
        self.assertNotIn("row.starting", zone)
        pose = between(board, "  function poseOf(row) {", "  // The one dot and one word of a row")
        self.assertNotIn("row.starting", pose)

    def test_the_rows_the_list_draws_carry_the_newest_state_the_page_saw(self) -> None:
        board = source("board.js")
        self.assertIn("rows = raw.map((row) => STATEV.take(row))", board)
        self.assertIn("raw = data.rows; rows = raw.map((row) => STATEV.take(row))", board)
        self.assertIn("data.rows === raw", board)  # the comparison is against what the board sent (the identity of the rows), not against the patched copies

    def test_the_run_mark_of_a_row_counts_from_working_since(self) -> None:
        status = source("status.js")
        self.assertIn("function runMark(since, key, focusable)", status)
        self.assertIn("run: (data, key, focus) => runMark(stateInfo(data, live).since, key, focus)", status)
        self.assertNotIn("chat.started_at", status)


@unittest.skipUnless(NODE, "node is not installed")
class SuperStateTests(unittest.TestCase):
    def run_super(self, body: str) -> None:
        block = between(source("super.js"), "  const MATE = {you:", "  const BLOCKS = new Set(")
        script = COMMON_STUBS + common_state_block() + "\n" + block + "\n" + body
        done = run_node(script)
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)

    def test_an_avatar_is_the_kind_of_the_rows_state_and_the_header_counts_are_counted_from_the_avatars(self) -> None:
        self.run_super(r"""
const mate = (task, state, why, v, extra) => Object.assign({task, state: "idle", count: 0, row_state: state, state_why: why, state_v: v, working_since: ""}, extra);
const mates = [mate("w", "working", "turn", 1), mate("s", "working", "stuck", 1, {idle_s: 180}), mate("g", "working", "starting", 1), mate("q", "waiting", "go-plan", 1, {count: 1}), mate("e", "error", "error", 1),
  mate("p", "paused", "paused", 1), mate("z", "quiet", "quiet", 1), mate("n", "unheld", "no-session", 1)];
const result = settled({status: {watching: 8, oldest_s: 40, as_of: "x", working: 99, waiting: 99}, mates, items: []});
const kinds = Object.fromEntries(result.mates.map((one) => [one.task, one.state]));
assert.deepStrictEqual(kinds, {w: "work", s: "stuck", g: "start", q: "you", e: "error", p: "idle", z: "idle", n: "idle"});
const status = result.status;
assert.deepStrictEqual([status.working, status.waiting, status.stuck, status.error], [3, 1, 1, 1]);   // stuck is a mark on Working: it counts as working
assert.deepStrictEqual([status.resting, status.idle, status.paused, status.quiet, status.unheld], [3, 3, 1, 1, 1]);   // Resting holds paused, quiet and no session; Paused counts only the put-aside ones (the list's Paused filter)
assert.strictEqual(status.watching, 8); assert.strictEqual(status.oldest_s, 40);
// the words: one word per state, the reason only in the hover
assert.strictEqual(mateWords(mates[0], "work"), "board.state.word.working");
assert.ok(mateWords(mates[1], "stuck").startsWith("board.state.word.working\nboard.state.stuck.tip"));
assert.strictEqual(mateWords(mates[3], "you"), "board.state.word.waiting");
""")

    def test_an_older_answer_does_not_paint_over_a_newer_state(self) -> None:
        self.run_super(r"""
const mate = (v, state) => ({task: "x", state: "idle", count: 0, row_state: state, state_why: state === "waiting" ? "stopped" : "turn", state_v: v, working_since: ""});
assert.strictEqual(settled({status: {}, mates: [mate(20, "working")], items: []}).mates[0].state, "work");
assert.strictEqual(settled({status: {}, mates: [mate(19, "waiting")], items: []}).mates[0].state, "work");   // built before, arrived after
assert.strictEqual(settled({status: {}, mates: [mate(21, "waiting")], items: []}).mates[0].state, "you");
// an older board (no row_state) keeps its own words
assert.strictEqual(mateKind({task: "y", state: "stuck"}), "stuck");
""")

    def test_the_badge_counts_what_the_list_calls_waiting(self) -> None:
        block = between(source("super.js"), "  function waiting(rows) {", "  // A link to the task page")
        script = COMMON_STUBS + common_state_block() + "\n" + block + r"""
const rows = [{status: "open", state: "waiting", waiting_why: "go-plan"}, {status: "open", state: "waiting", waiting_why: "stopped"}, {status: "open", state: "working", waiting_why: "req"},
  {status: "open", state: "paused", waiting_why: "plan", paused_since: "x"}, {status: "closed", state: "closed"}];
assert.strictEqual(waiting(rows), 2);                   // a go-* mark waits, a wait held back by a running turn does not, a paused task does not
"""
        done = run_node(script)
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)

    def test_the_super_card_names_the_stopped_wait_with_the_list_word_and_the_go_wait_has_its_word(self) -> None:
        for language in ("en", "zh"):
            words = table(language)
            self.assertEqual(words["super.why.stopped"], words["board.state.word.waiting"], language)  # F6/A13: one word for one state
            self.assertTrue(words["super.why.go"], language)
        self.assertIn('"go-plan": "super.why.go"', source("super.js"))

    def test_the_graph_groups_follow_the_state_and_the_rest_group_is_called_resting(self) -> None:
        wb = source("wbpanels.js")
        kind = between(wb, "  function kindOf(row) {", "  const RANK")
        self.assertNotIn("waiting_why", kind)
        self.assertNotIn("paused_since", kind)
        self.assertIn('if (state === "waiting") return "wait";', kind)
        self.assertEqual(table("en")["super.wb.grp.idle"], "Resting")
        self.assertIn("super.head.paused", wb)  # the Resting group says in its hover how many are put aside
        sup = source("super.js")
        self.assertIn("pausedMark(status)", sup)
        self.assertEqual(sup.count("...pausedMark(status)"), 2)  # the header and the workbench's header


class MessagesTests(unittest.TestCase):
    KEYS = ["board.state.word." + name for name in ("working", "waiting", "error", "paused", "quiet", "unheld", "closed", "new", "broken")] + [
        "board.state.stuck.tip", "board.state.stale", "board.dialog.moved.answer", "board.dialog.moved.approve", "board.ready.restart.title", "board.ready.restart.sub",
        "super.why.go", "super.head.paused", "super.head.paused.tip"]

    def test_the_new_words_are_in_both_languages_and_in_a_prefix_the_page_carries(self) -> None:
        for language in ("en", "zh"):
            words = table(language)
            for key in self.KEYS:
                self.assertTrue(words.get(key), f"{language} {key}")
                self.assertTrue(key.startswith(taskhtml.TEXT_PREFIXES), key)  # the page only carries these prefixes: a key outside would show as its own name

    def test_the_words_of_a_state_are_not_written_twice(self) -> None:
        for language in ("en", "zh"):
            words = table(language)
            for key in ("br.word.waits", "br.word.working", "desk.rw.state.waits", "desk.live.working", "desk.live.input", "desk.live.stale"):
                self.assertNotIn(key, words, key)


@unittest.skipUnless(NODE, "node is not installed")
class DecisionWindowTests(unittest.TestCase):
    def run_guard(self, body: str) -> None:
        block = between(source("serve.js"), "  const guards = new Set();", "  function dialog(children, informs, opts) {")
        script = r"""
const assert = require("assert");
const stack = [];
let watchers = [];
const rows = {};
const STORE = {on: () => true, get: (task) => rows[task], watch: (fn) => watchers.push(fn)};
const fakeBox = () => { const said = {classList: {add() {}}, setAttribute() {}, replaceChildren(text) { this.text = text; }}; const buttons = ["go", "cancel"].map((name) => ({name, disabled: false, title: "", classList: {add() {}}}));
  return {said, buttons, dataset: {}, querySelectorAll: () => [buttons[0]], querySelector: () => said}; };
""" + block + "\n" + body
        done = run_node(script)
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)

    def test_a_window_turns_its_button_off_and_says_why_when_its_state_moved_on(self) -> None:
        self.run_guard(r"""
const box = fakeBox(); stack.push(box);
guards.add({box, task: "a", why: (row) => (row.state === "working" ? "" : "not working now")});
rows.a = {state: "working"};
startGuard(); assert.strictEqual(watchers.length, 1);
guardAll();
assert.strictEqual(box.buttons[0].disabled, false); assert.strictEqual(box.dataset.moved, undefined);     // the state still applies: nothing happens
rows.a = {state: "waiting"};
guardAll();                                                                                           // the turn ended while the window was open
assert.strictEqual(box.buttons[0].disabled, true); assert.strictEqual(box.said.text, "not working now"); assert.strictEqual(box.dataset.moved, "1");
assert.strictEqual(guards.size, 0);                                                                    // said once
startGuard(); assert.strictEqual(watchers.length, 1);                                                  // one watcher for all windows
""")

    def test_a_pending_row_a_missing_row_and_a_closed_window_change_nothing(self) -> None:
        self.run_guard(r"""
const box = fakeBox(), shut = fakeBox(); stack.push(box);
guards.add({box, task: "a", why: () => "moved"}); guards.add({box: shut, task: "b", why: () => "moved"});
rows.a = {pending: true};
guardAll();
assert.strictEqual(box.dataset.moved, undefined);                // a row the board has not confirmed yet says nothing
assert.strictEqual(guards.size, 1);                              // the window that was closed is let go; it was never touched
assert.strictEqual(shut.dataset.moved, undefined);
delete rows.a; guardAll(); assert.strictEqual(box.dataset.moved, undefined);
""")

    def test_the_allow_answer_and_approval_windows_are_guarded_by_what_they_ask_about(self) -> None:  # 1.9.2 (N5): Stop has no window now (the held look is its confirm), so it needs no guard
        chat = source("chat.js")
        self.assertNotIn("board.dialog.moved.stop", chat)
        confirm = between(chat, "  function confirm(row) {", "  // The answers as words for a receipt")
        self.assertIn('now.ask.kind === "confirm" && now.ask.id === found.id', confirm)
        question = between(chat, "  function question(row) {", "  function ")[:0] or chat[chat.index("  function question(row) {"):]
        self.assertIn('now.ask.kind === "question" && now.ask.id === found.id', question)
        self.assertIn("if (view.box.dataset.moved) send.disabled = true;", question)  # typing in a field does not turn the button on again
        serve = source("serve.js")
        self.assertIn('const WAIT_OF = {"approve-plan": "plan", "confirm-req": "req", "approve-promote": "promote"};', serve)
        self.assertIn("now.waiting_why === WAIT_OF[item.action]", serve)
        self.assertIn("const moved = Boolean(view && view.box.dataset.moved);", serve)


@unittest.skipUnless(NODE, "node is not installed")
class OffWorkTests(unittest.TestCase):
    def test_the_counts_and_the_rows_stay_until_the_whole_action_is_done_then_change_once(self) -> None:
        board = source("board.js")
        self.assertIn("if (openMenu || shifting || ringPop || renaming) { later = data; return; }", board)  # 1.9.5: the ring panel and a rename box hold the redraw too
        self.assertIn("shiftPressed = action;", board)                       # 1.9.2 (N5): the press is held first (its stamp is drawn meanwhile); the lock begins when the board starts to work it out
        self.assertIn("shifting = shiftPressed;", board)
        block = between(board, "  function releaseShift(action) {", "  // --- the line beside")
        script = r"""
const assert = require("assert");
let shifting = "x", keepOrder = false, orderKept = [], follows = 0, marks = [{state: "sent"}], timers = [];
const stored = () => true;
const STORE = {marks: () => marks, live: () => true};
const follow = () => { follows += 1; orderKept.push(keepOrder); };
const setTimeout = (fn) => { timers.push(fn); return 0; };
""" + block + r"""
releaseShift("offwork");
assert.strictEqual(follows, 0); assert.strictEqual(shifting, "x");        // a mark of the action is still live: nothing is drawn, the numbers stay
marks = [{state: "done"}];
timers.shift()();
assert.strictEqual(follows, 1); assert.strictEqual(shifting, ""); assert.deepStrictEqual(orderKept, [true]); assert.strictEqual(keepOrder, false);  // the rows keep the order they had in that one drawing          // done: the list is drawn once with the final rows and counts
"""
        done = run_node(script)
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)


class HostRestartTests(unittest.TestCase):
    def test_the_first_minute_of_a_starting_host_is_a_neutral_note_not_the_red_alarm(self) -> None:
        bar = source("readybar.js")
        self.assertIn('const SOFT = ["host-starting", "connecting", "models", "cli-starting"], SOFT_FOR = 60000 * Math.max(1, Number(DATA.pace) || 1);', bar)
        self.assertIn("problem.key === \"copilot\" && SOFT.includes(problem.code)", bar)
        self.assertIn('h("section", {class: "rd-bar rd-soft", role: "status", title: t("board.ready.restart.sub")', bar)  # a status, not an alert; 1.9.2 (R2): its second line is the hover
        self.assertNotIn('h("div", {class: "rd-grp"}, t("board.ready.restart.sub"))', bar)
        self.assertIn("calm ? restarting() : red(required)", bar)
        # every other problem (signed out, no gh, switched off, a host that failed, a failed doctor) is red at once
        for code in ("signin", "refused", "no-gh", "gh-broken", "no-code", "off", "host-failed"):
            self.assertNotIn(f'"{code}"', bar.split("const SOFT = ", 1)[1].split(";", 1)[0])


class StaleAndRoundClockTests(unittest.TestCase):
    def test_the_live_tab_says_it_is_stale_only_when_the_board_did_not_answer(self) -> None:
        live = source("live.js")
        self.assertIn("if (error && error.offline) st.fails += 1; if (st.fails >= 2) showStale();", live)  # a refusal or a slow answer is not a missing answer
        self.assertIn("STALE.watch((on) =>", live)  # and the link down for over 10 s is
        self.assertNotIn("desk.live.stale", live)
        self.assertNotIn("stale.hidden = false; }).then", live)

    def test_the_head_the_bottom_line_and_the_round_bar_run_on_the_one_work_clock(self) -> None:
        live = source("live.js")
        self.assertIn("when = info.working && !isNaN(info.since) ? info.since + st.skew : NaN;", live)
        bar = between(live, "  function paintBar(data) {", "  function barTop()")
        self.assertIn("work.since + st.skew", bar)
        self.assertIn("JSON.stringify([me && me.text, facts, runningSince, took, st.filter])", bar)  # a new turn of the same task does not restart the bar's clock
        desk = source("desk.js")
        self.assertIn("stateMark(STATEV.take(desk), live)", desk)
        self.assertIn("stateMark(STATEV.take(Object.assign({}, desk, over)), served())", desk)
        for key in ("state_v", "state_why", "working_since"):
            self.assertIn(f'"{key}"', between(desk, "  const STATE_KEYS = [", "  function paintStoreState"))

    def test_the_task_window_rail_uses_the_same_word(self) -> None:
        win = source("taskwin.js")
        look = between(win, "  function lookOf(row) {", "  // The hover card of a task's avatar")
        self.assertIn("stateInfo(STATEV.take(row), true)", look)
        self.assertIn('heldCall(row) ? "held" : "wait"', look)  # 1.9.5: a call held for approval is the one thing the rail adds to the row's own state
        self.assertNotIn("working_since", look)


if __name__ == "__main__":
    unittest.main()
