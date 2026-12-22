"""1.9.5, step 3: the autorun questions are answered one at a time, in a window.

The page's window logic (autorun.js, the part between `model:start` and `model:end`: no DOM) runs in node, as tests/test_intents.py runs the intent layer: how many are filled in, the filter "Not filled", Prev / Next,
what a send carries (only what is filled in), a draft that is kept and the list that changes under it. What the window looks like was checked on a lab copy (screenshots in the goal's test/step3/).
Also pinned here: the send is a held decision in the page and on the board (the two lists are compared in test_hold), the answer keeps its line breaks, and the card no longer prints every question.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import support  # noqa: F401 - the engine on sys.path

from modules.task import boardacts

WEB = Path(__file__).resolve().parents[1] / "engine" / "modules" / "task" / "web"
CORE = Path(__file__).resolve().parents[1] / "engine" / "core"
NODE = shutil.which("node")


def source() -> str:
    return (WEB / "autorun.js").read_text(encoding="utf-8")


def model() -> str:
    text = source()
    a = text.index("// ---- model:start")
    return text[a:text.index("// ---- model:end", a)]


SCRIPT = r"""
const assert = require("assert");
%s
const Q = (n, extra) => Object.assign({id: "Q" + n, step: 2 + Math.floor((n - 1) / 5), checkpoint: null, text: "question " + n, why: "", options: [{label: "A"}, {label: "B"}], leaning: [], answered: false}, extra || {});
const list = Array.from({length: 12}, (_, i) => Q(i + 1));
const check = (name, fn) => { try { fn(); } catch (error) { console.error("FAIL " + name + ": " + error.message); process.exitCode = 1; } };

check("a list drops what is answered; the window starts on the first one not filled in", () => {
  const state = AUTOQ.create([Q(1, {answered: true}), Q(2), Q(3)], {Q2: {text: "x"}});
  assert.deepStrictEqual(state.items.map((i) => i.id), ["Q2", "Q3"]);
  assert.strictEqual(state.cur, "Q3", "Q2 has a draft: the first open one without is shown");
  assert.strictEqual(AUTOQ.create([], {}).cur, "");
  assert.strictEqual(AUTOQ.create(null, null).items.length, 0);
});

check("filled counts an option (also the first, number 0) or a note that is not only spaces", () => {
  const state = AUTOQ.create(list, {});
  assert.deepStrictEqual(AUTOQ.counts(state), {open: 12, filled: 0, left: 12});
  AUTOQ.setOption(state, "Q1", 0);
  AUTOQ.setText(state, "Q2", "   \n  ");
  AUTOQ.setText(state, "Q3", "a note");
  assert.deepStrictEqual(AUTOQ.counts(state), {open: 12, filled: 2, left: 10});
  assert.ok(!("Q2" in state.drafts), "spaces alone are no answer and leave no draft");
  AUTOQ.setOption(state, "Q1", 0);
  assert.deepStrictEqual(AUTOQ.counts(state), {open: 12, filled: 1, left: 11}, "the same option again takes it back");
});

check("the filter: Not filled hides what is filled in, but not the one being typed in", () => {
  const state = AUTOQ.create(list, {});
  AUTOQ.setText(state, "Q1", "x"); AUTOQ.setText(state, "Q2", "y");
  state.filter = "open"; state.cur = "Q5";
  assert.deepStrictEqual(AUTOQ.visible(state).map((i) => i.id), ["Q3", "Q4", "Q5", "Q6", "Q7", "Q8", "Q9", "Q10", "Q11", "Q12"]);
  state.cur = "Q1";
  assert.ok(AUTOQ.visible(state).some((i) => i.id === "Q1"), "the one shown stays in the list while it is typed in");
  state.filter = "all";
  assert.strictEqual(AUTOQ.visible(state).length, 12);
});

check("the groups: by step, by check, then the task's own; in the order they first appear", () => {
  const items = [Q(1, {step: 7}), Q(2, {step: 2, checkpoint: 2}), Q(3, {step: 0}), Q(4, {step: 7}), Q(5, {step: 3})];
  const groups = AUTOQ.groups(AUTOQ.create(items, {}));
  assert.deepStrictEqual(groups.map((g) => [g.key, g.items.map((i) => i.id)]), [["step:7", ["Q1", "Q4"]], ["check:2", ["Q2"]], ["task", ["Q3"]], ["step:3", ["Q5"]]]);
});

check("Prev / Next walk the list as it is shown and stop at the ends", () => {
  const state = AUTOQ.create(list, {});
  assert.strictEqual(AUTOQ.move(state, -1), false);
  assert.strictEqual(AUTOQ.move(state, 1), true); assert.strictEqual(state.cur, "Q2");
  state.cur = "Q12"; assert.strictEqual(AUTOQ.move(state, 1), false); assert.strictEqual(state.cur, "Q12");
  AUTOQ.setText(state, "Q2", "x"); AUTOQ.setText(state, "Q3", "x");
  state.filter = "open"; state.cur = "Q1";
  AUTOQ.move(state, 1);
  assert.strictEqual(state.cur, "Q4", "with the filter on, Next skips what is filled in");
});

check("1.9.7 (B3): with the list grouped by step, Prev / Next follow the list, not the question numbers", () => {
  const items = [Q(1, {step: 1}), Q(2, {step: 2}), Q(3, {step: 3}), Q(4, {step: 1}), Q(5, {step: 2})];
  const state = AUTOQ.create(items, {});
  assert.deepStrictEqual(AUTOQ.ordered(state).map((i) => i.id), ["Q1", "Q4", "Q2", "Q5", "Q3"]);
  state.cur = "Q1";
  const seen = [];
  while (AUTOQ.move(state, 1)) seen.push(state.cur);
  assert.deepStrictEqual(seen, ["Q4", "Q2", "Q5", "Q3"]);
  assert.strictEqual(AUTOQ.move(state, -1), true); assert.strictEqual(state.cur, "Q5");
});

check("a send carries only what is filled in: an option, a note, or both", () => {
  const state = AUTOQ.create(list, {});
  AUTOQ.setOption(state, "Q3", 1);
  AUTOQ.setText(state, "Q4", "line one\nline two");
  AUTOQ.setOption(state, "Q7", 0); AUTOQ.setText(state, "Q7", "but not on bank holidays");
  AUTOQ.setText(state, "Q9", "  ");
  const body = AUTOQ.body(state, "task-a");
  assert.deepStrictEqual(body, {task: "task-a", answers: [{id: "Q3", option: 1}, {id: "Q4", text: "line one\nline two"}, {id: "Q7", option: 0, text: "but not on bank holidays"}]});
  assert.strictEqual(AUTOQ.body(AUTOQ.create(list, {}), "t").answers.length, 0);
});

check("a draft is kept: what is exported comes back into a new window; a changed list drops the drafts of what is gone", () => {
  const state = AUTOQ.create(list, {});
  AUTOQ.setText(state, "Q4", "kept\nwith a break"); AUTOQ.setOption(state, "Q6", 1);
  const saved = AUTOQ.export(state);
  saved.Q4.text = "changed outside";
  assert.strictEqual(state.drafts.Q4.text, "kept\nwith a break", "the export is a copy");
  const again = AUTOQ.create(list, AUTOQ.export(state), "Q6");
  assert.deepStrictEqual([again.cur, AUTOQ.counts(again).filled, again.drafts.Q4.text], ["Q6", 2, "kept\nwith a break"]);
  const synced = AUTOQ.sync(again, list.filter((i) => i.id !== "Q4"));
  assert.deepStrictEqual([Object.keys(synced.drafts), synced.cur, synced.items.length], [["Q6"], "Q6", 11]);
  assert.strictEqual(AUTOQ.sync(AUTOQ.create(list, {}), list.filter((i) => i.id !== "Q1")).cur, "Q2", "the one shown is gone: the first one not filled in");
});

check("a held send hides its questions from the card (Undo brings them back); the note has the cap", () => {
  assert.deepStrictEqual(AUTOQ.without(list, ["Q1", "Q2"]).length, 10);
  assert.deepStrictEqual(AUTOQ.without(list, []).length, 12);
  assert.strictEqual(AUTOQ.without(null, ["Q1"]).length, 0);
  const state = AUTOQ.create(list, {});
  AUTOQ.setText(state, "Q1", "x".repeat(AUTOQ.MAX + 500));
  assert.strictEqual(state.drafts.Q1.text.length, AUTOQ.MAX);
  assert.strictEqual(AUTOQ.MAX, 1000);
});
"""


@unittest.skipUnless(NODE, "node is not installed")
class WindowLogicTests(unittest.TestCase):
    def test_the_window_logic(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "run.js"
            script.write_text(SCRIPT % model(), encoding="utf-8")
            done = subprocess.run([NODE, str(script)], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)


def held_code() -> str:
    text = source()
    a = text.index("  // (autorun fence) The commands left")
    return text[a:text.index("  function cardNodes(card) {", a)]


HELD = r"""
const assert = require("assert");
function h(tag, attrs, ...kids) {
  const node = {tag, attrs: attrs || {}, kids: kids.flat(9).filter((kid) => kid !== null && kid !== undefined), on: {}, textContent: "", disabled: Boolean(attrs && attrs.disabled !== null && attrs.disabled !== undefined)};
  node.addEventListener = (name, fn) => { node.on[name] = fn; };
  return node;
}
const t = (key, args) => key + (args ? JSON.stringify(args) : "");
const oneLine = (text, n) => String(text).slice(0, n);
const MDLITE = {line: (text) => [String(text)], plain: String, flat: String};
const calls = [];
const ACTIONS = {call: (path, body) => { calls.push([path, body]); return {then: () => {}}; }};
const SERVE = {}, paintAgain = () => {};
const watching = {allHeld: "", sent: new Set(), shown: ""};
%s
const all = (node, cls, out = []) => { if (!node || typeof node !== "object") return out; if (String(node.attrs.class || "").split(" ").includes(cls)) out.push(node); node.kids.forEach((kid) => all(kid, cls, out)); return out; };
const item = (n, extra) => Object.assign({id: "H" + n, step: n, command: "cmd " + n, why: "w", ask: "ask " + n}, extra);
const card = (blocked, other) => ({task: "t", blocked, blocked_other: other || []});

assert.strictEqual(blockedNode(card([])), null);
let box = blockedNode(card([item(1, {command: "x".repeat(4000)})]));
assert.strictEqual(all(box, "hl-row").length, 1);
assert.strictEqual(all(box, "hl-cmd")[0].kids[0].length, 4000, "the whole command; the style clamps it");
assert.strictEqual(all(box, "hl-more").length, 0);
assert.strictEqual(all(box, "hl-view").length, 1);
const button = all(box, "hl-ask")[0];
button.on.click(); button.on.click();
assert.strictEqual(calls.length, 1, "a second click sends nothing");
assert.deepStrictEqual(calls[0], ["/api/send", {task: "t", kind: "answer", body: "ask 1", lang: "", note: ""}]);
assert.strictEqual(all(blockedNode(card([item(1)])), "hl-ask")[0].disabled, true, "drawn again: still sent");

const twelve = card(Array.from({length: 12}, (_, i) => item(i + 2)), [item(20), item(21)]);
box = blockedNode(twelve);
assert.strictEqual(all(box, "hl-row").length, 3);
assert.ok(all(box, "hl-more")[0].kids[0].includes('"n":9'));
assert.ok(all(box, "hl-info")[0].attrs.title.includes("cmd 21"));
all(box, "hl-more")[0].on.click();
assert.strictEqual(all(blockedNode(twelve), "hl-row").length, 12);
assert.strictEqual(all(blockedNode(card([item(30, {ask: ""})])), "hl-ask").length, 0, "a closed task or no chat: no button");
"""


@unittest.skipUnless(NODE, "node is not installed")
class HeldCommandsTests(unittest.TestCase):
    def test_the_rows_of_the_commands_left_for_the_person(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "run.js"
            script.write_text(HELD % held_code(), encoding="utf-8")
            done = subprocess.run([NODE, str(script)], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)

    def test_nothing_is_offered_while_the_run_is_on(self) -> None:
        self.assertIn("if (!on) { const blocked = blockedNode(card);", source())


class PagePinsTests(unittest.TestCase):
    def test_the_answers_path_is_held_on_the_board_and_in_the_page(self) -> None:
        self.assertIn("/api/autorun/answers", boardacts.HOLD_PATHS)
        page = (WEB / "actions.js").read_text(encoding="utf-8")
        self.assertIn('"autorun/answers"', page)
        self.assertIn("autorun/answers", ["/".join(path.split("/")[2:]) for path in boardacts.HOLD_PATHS])

    def test_the_card_draws_one_line_and_the_window_and_the_old_wall_is_gone(self) -> None:
        text = source()
        self.assertIn("function openAnswers(task)", text)
        self.assertIn('"/api/autorun/answers"', text)
        self.assertIn("ACTIONS.placed(call", text, "the window closes when the board has taken the held send")
        self.assertIn('{act: "autorun answers", key: "answers", ids}', text)
        for gone in ("const ready = ", "desk.sa.run.send.need", 'class: "ar-qs"', "ar-other"):
            self.assertNotIn(gone, text)
        self.assertIn(".ar-sent", (WEB / "intent.js").read_text(encoding="utf-8"), "the green card of the held send is painted like the other decision cards")

    def test_a_press_that_changes_nothing_in_the_messages(self) -> None:
        for lang in ("en", "zh"):
            table = json.loads((CORE / f"messages.{lang}.json").read_text(encoding="utf-8"))
            for key in ("desk.aq.open", "desk.aq.title", "desk.aq.send", "desk.aq.send.one", "desk.aq.filled", "desk.aq.later", "waits.decide.word.autorun-answers"):
                self.assertIn(key, table, f"{key} in {lang}")
            self.assertNotIn("desk.sa.run.send.need", table)


if __name__ == "__main__":
    unittest.main()
