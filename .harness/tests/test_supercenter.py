"""Super agent rework, step 9: the notes in the centre, the backlog, the header and the bill (super.js, workbench.js, super.css, workbench.css).
The pure parts (which note a card takes, the rows, the backlog lines, the bill) run in node with the page's globals stubbed; the rest of the drawing is read from the page text and was looked at in a browser."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import support  # noqa: F401 - puts the engine on the path

WEB = Path(__file__).resolve().parents[1] / "engine" / "modules" / "task" / "web"
CORE = Path(__file__).resolve().parents[1] / "engine" / "core"
NODE = shutil.which("node")
PREFIXES = ("super.center.", "super.head.", "super.bill.")


def source(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


def tables() -> list:
    return [json.loads((CORE / f"messages.{lang}.json").read_text(encoding="utf-8")) for lang in ("en", "zh")]


class CenterWordsTests(unittest.TestCase):
    def test_every_key_the_centre_names_is_in_both_languages_with_the_same_places(self) -> None:
        en, zh = tables()
        used = set()
        for name in ("super.js", "workbench.js"):
            used |= {key for key in re.findall(r'"(super\.(?:center|head|bill)\.[a-z0-9.]+)"', source(name)) if not key.endswith(".")}
        self.assertGreater(len(used), 25)
        for key in sorted(used):
            self.assertIn(key, en, key)
            self.assertIn(key, zh, key)
            self.assertEqual(set(re.findall(r"\{(\w+)\}", en[key])), set(re.findall(r"\{(\w+)\}", zh[key])), key)

    def test_the_new_words_are_all_used(self) -> None:
        en, _ = tables()
        text = source("super.js") + source("workbench.js")
        for key in en:
            if key.startswith(("super.center.", "super.bill.")):
                self.assertIn(f'"{key}"', text, key)

    def test_no_chinese_and_no_colour_value_in_the_new_style(self) -> None:
        for name in ("super.js", "workbench.js", "super.css", "workbench.css"):
            self.assertIsNone(re.search("[一-鿿]", source(name)), name)
        block = source("super.css").split("Step 9, the notes in the centre")[1]
        self.assertIsNone(re.search(r"#[0-9a-fA-F]{3,6}\b|rgba?\(", block))  # tokens.css only


class CenterPageTests(unittest.TestCase):
    def test_the_note_rows_are_the_wait_cards_with_a_bar_and_the_settled_ones_are_one_line(self) -> None:
        script, style = source("super.js"), source("super.css")
        for needle in ("function drawNotes()", "function dimRow(", "function placeNote(", "planNotes(notes", "node.classList.add(\"note\", \"nk-\" + one.kind)", "if (inCentre) drawNotes();  // the row stays"):
            self.assertIn(needle, script)
        for needle in (".sa-row.note .sa-bub{border-left:4px solid var(--bar)", ".sa-row.note.dim .sa-bub", ".sa-nline{", ".sa-nsum{"):
            self.assertIn(needle, style)
        self.assertEqual(script.count("buttonsFor(entry.item)"), 1)  # the buttons are the card's own: no second copy of their logic

    def test_a_wait_with_no_note_is_still_a_row_and_nothing_polls(self) -> None:
        script = source("super.js")
        self.assertIn('key: "i" + entry.item.id', script)
        self.assertEqual(script.count("setInterval("), 2)  # the accept countdown and the wait for a reopen: this step adds none
        self.assertNotIn("setTimeout(drawNotes", script)

    def test_the_super_pane_turns_the_centre_on(self) -> None:
        script = source("workbench.js")
        self.assertIn("if (superView.centre) superView.centre(true);", script)  # 1.9: the wait cards are rows of the chat; the board's list is the queue

    def test_the_header_is_the_top_bar_and_report_goes_through_ask(self) -> None:
        script, bench = source("super.js"), source("workbench.js")
        self.assertIn('ask({kind: "report"}, t("super.head.report"))', script)
        self.assertIn("reportBtn.disabled = Boolean(talkOff()) || thinkingNow()", script)
        self.assertIn('SERVE.call("/api/super/settings", {}, 30)', script)
        self.assertIn('{set: {stop_summary: !stopSum}}', script)
        self.assertIn("quick.append(reportBtn, sumBtn, SUPERDAY.button", script)  # S3: Report, Stop summary and Today sit in the row above the input
        self.assertNotIn("hbarNode", bench)


@unittest.skipUnless(NODE, "node is not installed")
class CenterOneRowTests(unittest.TestCase):
    """The same news is one row in the centre: a task's last words have no row of their own there, the card carries them and opens them in place."""

    def test_the_words_row_is_hidden_in_the_centre_and_the_card_carries_the_words(self) -> None:
        self.assertIn(".sa.sa-centre .sa-row.sayrow{display:none}", source("super.css"))
        page = source("super.js")
        self.assertIn("SAYS_SHOWN.get(entry.item.id)", page)  # the card's words are the whole last message when there is one
        show = page.split("function showSay(item) {", 1)[1].split("\n    }\n", 1)[0]
        self.assertLess(show.index("if (inCentre)"), show.index("setFilter"))  # in the centre it never scrolls to the hidden row


class CenterLogicTests(unittest.TestCase):
    def run_js(self, name: str, global_name: str, body: str) -> str:
        script = r"""
const fs = require("fs"), assert = require("assert");
const code = fs.readFileSync(process.argv[2], "utf8");
const stub = {matchMedia: null, addEventListener() {}};
const doc = {documentElement: {classList: {contains: () => false}}, addEventListener() {}};
const make = new Function("window", "document", "t", "clock", "amount", "h", code + "\nreturn """ + global_name + r""";");
const M = make(stub, doc, (k) => k, (s) => s + "s", (v) => String(v), () => null);
""" + body
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "check.js"
            file.write_text(script, encoding="utf-8")
            done = subprocess.run([NODE, str(file), str(WEB / name)], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)
        return done.stdout

    def test_a_handled_card_offers_undo_only_for_exactly_one_matching_press(self) -> None:  # F27, lead rule: an unknown never passes
        self.run_js("super.js", "SUPER", r"""
const press = (cid, task, act, at, can) => ({by: "you", task, act, cid, at, undo: {can}});
const since = Date.parse("2026-12-01T10:00:00Z");
const rows = [press("c1", "t1", "pause", "2026-12-01T10:00:02Z", "undo"), press("c2", "t2", "pause", "2026-12-01T10:00:03Z", "undo"),
  press("c3", "t1", "resume", "2026-12-01T10:00:04Z", "undo"), press("c0", "t1", "pause", "2026-12-01T09:00:00Z", "undo"), press("c4", "t1", "accept", "2026-12-01T10:00:05Z", "none")];
assert.deepStrictEqual(M.undoPick(rows, "t1", "pause", since), {cid: "c1"});  // one: the task, the action and the time match; the older press is before the card was pressed
assert.deepStrictEqual(M.undoPick(rows, "t1", "stop", since), {why: "none"});  // zero: no press of that action
assert.deepStrictEqual(M.undoPick(rows, "t1", "accept", since), {why: "none"});  // the record allows no undo of it
assert.deepStrictEqual(M.undoPick(rows.concat([press("c5", "t1", "pause", "2026-12-01T10:00:06Z", "undo")]), "t1", "pause", since), {why: "many"});  // two: the board cannot tell which
assert.deepStrictEqual(M.undoPick(rows, "t1", "", since), {why: "unknown"});  // the card's action is not known
assert.deepStrictEqual(M.undoPick(null, "t1", "pause", since), {why: "none"});
""")

    def test_a_card_takes_the_open_note_of_its_task_and_kind_and_a_handled_note_is_one_line(self) -> None:
        out = self.run_js("super.js", "SUPER", r"""
const note = (id, task, kind, at, handled) => ({id, task, kind, at, handled: Boolean(handled), said: "", summary: ""});
const notes = [note("a", "t1", "wait", "2026-11-29T08:00:00Z", true), note("b", "t1", "wait", "2026-11-29T09:00:00Z"), note("c", "t2", "error", "2026-11-29T09:30:00Z"), note("d", "t3", "delivery", "2026-11-29T07:00:00Z", true)];
const e1 = {item: {id: "i1", task: "t1", why: "plan"}, noteId: "", done: false};
const e2 = {item: {id: "i2", task: "t2", why: "error"}, noteId: "", done: false};
const rows = M.planNotes(notes, [e1, e2], new Map(), 0);
const by = Object.fromEntries(rows.map((r) => [r.key, r]));
assert.strictEqual(e1.noteId, "b");   // the open note, not the handled one of the same task
assert.strictEqual(e2.noteId, "c");
assert.ok(by.nb.live && by.nc.live);           // live: the card with its buttons
assert.ok(!by.na.live && !by.nd.live);         // handled: one dim line
assert.deepStrictEqual(rows.map((r) => r.key), ["nd", "na", "nb", "nc"]);  // time order
assert.strictEqual(rows.cut, 0);
console.log("ok");
""")
        self.assertIn("ok", out)

    def test_a_wait_with_no_note_still_shows_and_a_folded_card_is_a_dim_row(self) -> None:
        out = self.run_js("super.js", "SUPER", r"""
const live = {item: {id: "w1", task: "t9", why: "confirm", since: "2026-11-29T10:00:00Z"}, noteId: "", done: false};
const gone = {item: {id: "w0", task: "t8", why: "plan"}, noteId: "", done: true};
const rows = M.planNotes([], [live, gone], new Map([["w0", 5]]), 99);
assert.strictEqual(rows.length, 2);
const by = Object.fromEntries(rows.map((r) => [r.key, r]));
assert.ok(by.iw1.live && by.iw1.entry === live && by.iw1.kind === "wait");
assert.ok(!by.iw0.live);
// a note of another kind does not take the card
const rows2 = M.planNotes([{id: "z", task: "t9", kind: "error", at: "", handled: false, said: "", summary: ""}], [{item: {id: "w1", task: "t9", why: "confirm"}, noteId: "", done: false}], new Map(), 1);
assert.strictEqual(rows2.filter((r) => r.live).length, 1);
assert.ok(rows2.some((r) => r.key === "nz" && !r.live));
console.log("ok");
""")
        self.assertIn("ok", out)

    def test_the_rows_are_bounded_and_a_waiting_card_is_never_cut(self) -> None:
        out = self.run_js("super.js", "SUPER", r"""
const notes = [];
for (let i = 0; i < 120; i++) notes.push({id: "n" + i, task: "t" + i, kind: "wait", at: new Date(Date.UTC(2026, 10, 29, 0, i)).toISOString(), handled: true, said: "", summary: ""});
const open = {item: {id: "x", task: "tx", why: "plan"}, noteId: "", done: false};
const rows = M.planNotes(notes, [open], new Map([["x", 1]]), 2);
assert.strictEqual(rows.length, 121);
assert.strictEqual(rows.dropped.size, rows.cut);
assert.ok(rows.length - rows.cut <= 50);
assert.ok(!rows.dropped.has(rows.find((r) => r.key === "ix")));  // the card that waits stays
assert.ok(rows.cut > 60);
console.log("ok");
""")
        self.assertIn("ok", out)

    def test_the_backlog_has_one_line_for_each_waiting_task_and_ignores_bad_items(self) -> None:
        out = self.run_js("super.js", "SUPER", r"""
const lines = M.waitLines([{task: "a", why: "plan"}, {task: "a", why: "error"}, {task: "b", why: "error"}, null, {why: "x"}, {task: 5}, "s"]);
assert.deepStrictEqual(lines.map((i) => i.task + ":" + i.why), ["a:plan", "b:error"]);
assert.deepStrictEqual(M.waitLines(undefined), []);
assert.deepStrictEqual(M.waitLines([]), []);
console.log("ok");
""")
        self.assertIn("ok", out)

    def test_the_bill_sums_to_the_super_agents_day(self) -> None:
        out = self.run_js("workbench.js", "WORKBENCH", r"""
const answer = {limit: 10, spent: 6, accounts: {code: {n: 7}, super: {n: 5, credits: 4.5, other: 1.5, by: {ask: {n: 2, credits: 2}, stop: {n: 3, credits: 2.5}}}, asked: {n: 2, credits: 0.5}}};
const bill = M.bill(answer);
const by = Object.fromEntries(bill.rows.map((r) => [r.key, r]));
assert.deepStrictEqual([by.code.n, by.code.credits], [7, 0]);
assert.deepStrictEqual([by.super.n, by.super.credits], [2, 2]);
assert.deepStrictEqual([by.stop.n, by.stop.credits], [3, 2.5]);
assert.strictEqual(by.other.credits, 1.5);
assert.strictEqual(by.asked.credits, 0.5);
assert.strictEqual(bill.total, answer.spent);   // code 0 + answers + stops + other = what the day spent; asked is apart
assert.strictEqual(M.bill({}), null);
assert.strictEqual(M.bill({accounts: "x"}), null);
const odd = M.bill({accounts: {code: {n: "x"}, super: {n: -3, credits: "y", by: 5}, asked: {n: 1, credits: null}}});
assert.deepStrictEqual(odd.rows.map((r) => r.key), ["code", "super", "stop", "asked"]);
assert.strictEqual(odd.rows[3].credits, null);   // unknown stays unknown
assert.strictEqual(odd.total, 0);
console.log("ok");
""")
        self.assertIn("ok", out)


if __name__ == "__main__":
    unittest.main()
