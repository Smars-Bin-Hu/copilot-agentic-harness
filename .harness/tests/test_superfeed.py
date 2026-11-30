"""What the super agent view draws around an answer (superfeed.js, superfeed.css, and the two guards of super.js `ask` and `drawInput`).
The words are checked by reading the page files; the drawing is run in node with the real superfeed.js, the real message table and a small fake DOM."""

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
REGISTRY = Path(__file__).resolve().parents[1] / "registry.json"
NODE = shutil.which("node")


def source(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


def tables() -> list:
    return [json.loads((CORE / f"messages.{lang}.json").read_text(encoding="utf-8")) for lang in ("en", "zh")]


class FeedWordsTests(unittest.TestCase):
    def test_every_feed_key_the_page_names_is_in_both_languages(self) -> None:
        used = set(re.findall(r'"(super\.feed\.[a-z0-9.]+)"', source("superfeed.js")))
        self.assertGreater(len(used), 30)
        for table in tables():
            for key in used:
                self.assertIn(key, table, key)

    def test_every_card_reason_has_a_chip_and_a_sentence(self) -> None:
        text = source("superfeed.js")
        for why in ("kind", "new-chat", "not-pressable", "doubt", "unpaired", "limit", "busy", "working", "words", "codes", "reopen-new", "reopen-unknown"):
            self.assertRegex(text, r'(?:"%s"|\b%s):\s*\["super\.feed\.card\.[a-z]+", "super\.feed\.card\.[a-z]+\.tip"\]' % (why, why), why)

    def test_the_words_are_in_the_table_next_to_the_other_super_keys_and_in_the_same_order(self) -> None:
        en, zh = tables()
        self.assertEqual([k for k in en if k.startswith("super.feed.")], [k for k in zh if k.startswith("super.feed.")])
        keys = list(en)
        self.assertEqual(keys[keys.index("super.quick.summary") + 1], "super.feed.did.done")

    def test_no_chinese_in_the_page_files(self) -> None:
        for name in ("superfeed.js", "superfeed.css", "super.js"):
            self.assertIsNone(re.search("[一-鿿]", source(name)), name)

    def test_the_file_starts_one_clock_only_for_held_rows_and_no_poll(self) -> None:
        text = source("superfeed.js")
        for word in ("requestAnimationFrame", "SERVE.read", "STORE.want"):
            self.assertNotIn(word, text)
        self.assertEqual(text.count("setInterval("), 1)  # the countdown of the held rows
        self.assertIn("clearInterval(clockTimer)", text)  # and it stops when no held row is left
        self.assertIn("UNDO_FREE);", text)  # lab run 2026-11-30: a talk that does not change calls no settle, so the Undo/Redo buttons are freed by time too
        self.assertEqual(re.findall(r'SERVE\.post\("([^"]+)"', text), ["/api/super/undo", "/api/super/unqueue"])
        self.assertNotIn("ACTIONS", text)  # a plain paired call: the `cid` of the ACTIONS machinery is the target of a press, here it is the press taken back

    def test_the_undo_words_are_in_both_languages_and_the_avatar_marks_are_wired(self) -> None:
        page = source("super.js")
        self.assertIn("SUPERFEED.badge(avatar, mate.task)", page)
        self.assertIn("SUPERFEED.badge(node,", page)
        self.assertIn("refresh: () => poll()", page)
        self.assertIn("AUTORUN.start(rowFor(task))", page)
        self.assertIn(".sf-cant{", source("superfeed.css"))
        self.assertIn(".hold-badge{", source("superfeed.css"))

    def test_the_test_is_registered(self) -> None:
        self.assertIn(".harness/tests/test_superfeed.py", REGISTRY.read_text(encoding="utf-8"))

    def test_the_two_guards_of_super_js_let_the_person_type_while_it_answers(self) -> None:
        page = source("super.js")
        self.assertIn("if (talkOff()) return;  // while it answers the server queues the words", page)
        self.assertNotIn("if (talkOff() || thinkingNow()) return;", page)
        self.assertIn("blocked = routing ? false : Boolean(off), quickOff = Boolean(talkOff()) || thinkingNow();", page)
        self.assertIn("SUPERFEED.queued({id: result.id", page)  # one bubble for queued words: the typed one is replaced by the queued one
        self.assertIn("dropYou(bubble);", page)


PRELUDE = r"""
const assert = require("assert"), fs = require("fs");
const W = process.argv[2], TEXT = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
class Text { constructor(text) { this.text = text; this.parentNode = null; } get textContent() { return this.text; } set textContent(v) { this.text = v; } remove() { if (this.parentNode) this.parentNode.children = this.parentNode.children.filter((k) => k !== this); this.parentNode = null; } }
class El {
  constructor(tag, attrs) { this.tag = tag; this.attrs = attrs || {}; this.className = this.attrs.class || ""; this.children = []; this.parentNode = null; this.hidden = false; this.style = {}; this.disabled = Boolean(this.attrs.disabled); this.listeners = {}; }
  get isConnected() { return true; }
  get title() { return this.attrs.title || ""; }
  set title(v) { this.attrs.title = v; }
  get firstChild() { return this.children[0] || null; }
  _adopt(kid) { if (kid.parentNode) kid.parentNode.children = kid.parentNode.children.filter((k) => k !== kid); kid.parentNode = this; }
  append(...kids) { for (const kid of kids.flat()) { if (kid === null || kid === undefined || kid === false) continue; const node = typeof kid === "object" ? kid : new Text(String(kid)); this._adopt(node); this.children.push(node); } }
  replaceChildren(...kids) { for (const k of this.children) k.parentNode = null; this.children = []; this.append(...kids); }
  remove() { if (this.parentNode) this.parentNode.children = this.parentNode.children.filter((k) => k !== this); this.parentNode = null; }
  addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
  click() { if (this.disabled) return; for (const fn of this.listeners.click || []) fn({}); }
  getAttribute(k) { return this.attrs[k] === undefined ? null : this.attrs[k]; }
  get classList() { const el = this; const list = () => el.className.split(" ").filter(Boolean); return {contains: (c) => list().includes(c), toggle(c, on) { const has = list().includes(c); if (on && !has) el.className = list().concat(c).join(" "); if (!on && has) el.className = list().filter((x) => x !== c).join(" "); }}; }
  get textContent() { return this.children.map((k) => k.textContent).join(""); }
  set textContent(v) { this.children = []; this.append(v); }
  all(test, out) { out = out || []; if (test(this)) out.push(this); for (const kid of this.children) if (kid.all) kid.all(test, out); return out; }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  byClass(c) { return this.all((el) => el.classList.contains(c)); }
  querySelectorAll(sel) { const c = sel.replace(/^\./, ""); return this.all((el) => el !== this && el.classList.contains(c)); }
}
const h = (tag, attrs, ...kids) => { const el = new El(tag, attrs); el.append(...kids); return el; };
const t = (key, values) => (Object.prototype.hasOwnProperty.call(TEXT, key) ? TEXT[key] : key).replace(/\{(\w+)\}/g, (w, n) => (values && n in values ? String(values[n]) : w));
const amount = (v) => (Math.abs(v - Math.round(v)) < 0.05 ? String(Math.round(v)) : v.toFixed(1));
const clock = (s) => Math.round(s / 60) + " min";
const posts = [];
const SERVE = {post: (path, body) => new Promise((ok, no) => posts.push({path, body, ok, no}))};
const settle = () => new Promise((r) => setImmediate(r));
function boot() {
  const make = new Function("h", "t", "amount", "clock", "SERVE", "PET", "Date", fs.readFileSync(W + "/superfeed.js", "utf8") + "\nreturn SUPERFEED;");
  const SF = make(h, t, amount, clock, SERVE, undefined, Date);
  const env = {added: [], asked: [], fronted: [], forms: [], refreshes: 0, talk: {messages: [], acting: false}, data: {items: []}};
  SF.bind({refresh: () => { env.refreshes += 1; }, form: (task) => env.forms.push(task), rich: (x) => x, ask: (body, label) => env.asked.push({body, label}), add: (node, mine) => env.added.push({node, mine}), data: () => env.data, talk: () => env.talk, front: (task) => env.fronted.push(task)});
  return {SF, env};
}
"""


@unittest.skipUnless(NODE, "node is not installed")
class FeedDrawingTests(unittest.TestCase):
    def run_js(self, body: str) -> None:
        with tempfile.TemporaryDirectory() as folder:
            words = Path(folder) / "words.json"
            words.write_text(json.dumps(tables()[0]), encoding="utf-8")
            file = Path(folder) / "check.js"
            file.write_text(PRELUDE + "\n(async () => {\n" + body + "\n})().then(() => console.log('ok'), (e) => { console.error(e); process.exit(1); });\n", encoding="utf-8")
            done = subprocess.run([NODE, str(file), str(WEB), str(words)], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)

    def test_under_draws_the_rows_of_what_the_board_did(self) -> None:
        self.run_js(r"""
const {SF, env} = boot();
const message = {id: "t1:agent", role: "agent", text: "ok", layer: "super", credits: 0.4, more: 12, proposals: [
  {kind: "send", ok: true, task: "orders-nightly-load", text: "Goal: fix the column names.", auto: "do", did: {status: "done", said: "", at: "x"}},
  {kind: "action", action: "archive", ok: true, task: "daily-load-check", auto: "do", did: {status: "failed", said: "one held call waits for you", at: "x"}},
  {kind: "action", action: "save report", ok: true, task: "fix-login-timeout", auto: "do", did: {status: "done", said: "", at: "x", file: ".workspace/reports/tasks/fix-login-timeout/report-2026-11-29.html"}},
  {kind: "action", action: "resume", ok: true, task: "kb-update-glossary", auto: "do", did: {status: "skipped", said: "", at: "x"}},
  {kind: "action", action: "close", ok: true, task: "report-columns-cleanup", auto: "do", did: {status: "unknown", said: "", at: "x"}},
  {kind: "action", action: "close", ok: true, task: "test-export", auto: "card", why: "new-chat"},
]};
const node = SF.under(message);
const text = node.textContent;
for (const part of ["✓", "✗", "–", "?", "Open task", "Failed: one held call waits for you", "report-2026-11-29.html", "Not pressed: an earlier step of this task did not end done", "12 more tasks were not in this report", "◆ 0.4", "Not done: it would start a new chat.", "The full text that was sent"]) assert.ok(text.includes(part), part + " in " + text);
assert.strictEqual(node.byClass("sf-full").length, 1);
assert.ok(node.byClass("sf-full")[0].textContent.includes("Goal: fix the column names."));
assert.ok(node.byClass("sf-out").some((n) => n.title.endsWith("report-2026-11-29.html")));  // the full path on hover
assert.ok(node.byClass("sf-chip")[0].title.includes("Starting a new one"));
assert.strictEqual(node.byClass("sf-mark")[0].title, "The super agent answered this. It cost 0.4 Credits.");
node.byClass("sf-open")[0].click();
assert.deepStrictEqual(env.fronted, ["report-columns-cleanup"]);
""")

    def test_the_four_looks_of_a_row_that_can_be_taken_back(self) -> None:
        self.run_js(r"""
const {SF, env} = boot();
const due = new Date(Date.now() + 6500).toISOString();
const did = (status, undo, extra) => Object.assign({status, said: "", at: "x", cid: "c-" + status, undo}, extra || {});
const message = {id: "u:agent", role: "agent", text: "ok", layer: "super", proposals: [
  {kind: "send", ok: true, task: "orders-nightly-load", text: "go", auto: "do", did: did("held", {can: "cancel", due, via: ""})},
  {kind: "action", action: "archive", ok: true, task: "beta-build", auto: "do", did: did("held", {can: "cancel", due, via: ""})},
  {kind: "action", action: "pause", ok: true, task: "kb-glossary", auto: "do", did: did("done", {can: "undo", due: "", via: "resume"})},
  {kind: "action", action: "pause", ok: true, task: "kb-two", auto: "do", did: did("undone", {can: "redo", due: "", via: "pause"})},
  {kind: "send", ok: true, task: "late-data", text: "x", auto: "do", did: did("undone", {can: "redo", due: "", via: "send"})},
  {kind: "action", action: "stop", ok: true, task: "late-data-glossary", auto: "do", did: did("done", {can: "none", due: "", via: ""})},
  {kind: "action", action: "autorun off", ok: true, task: "schema-drift-note", auto: "do", did: did("done", {can: "form", due: "", via: "autorun on"})},
  {kind: "send", ok: true, task: "gone", text: "x", auto: "do", did: did("expired", {can: "none", due: "", via: ""})},
  {kind: "action", action: "close", ok: true, task: "promoted-one", auto: "do", did: did("done", {can: "none", due: "", via: "", why: "reopen"})},
]};
const node = SF.under(message);
const rows = node.byClass("sf-row");
const text = (i) => rows[i].textContent;
assert.ok(text(0).includes("◷") && text(0).includes("Not sent yet · sends in 7 s") && text(0).includes("Undo"), text(0));
assert.ok(text(1).includes("Not archived yet · archives in 7 s"), text(1));
assert.strictEqual(node.byClass("sf-bar").length, 2);
assert.ok(parseInt(node.byClass("sf-bar")[0].style.width) > 50);
assert.ok(text(2).includes("✓") && text(2).includes("Undo"));
assert.ok(text(3).includes("↶") && text(3).includes("You undid it. The board pressed resume to put it back.") && text(3).includes("Redo") && !text(3).includes("nothing was sent"));
assert.ok(text(4).includes("Undone, nothing was sent") && text(4).includes("Redo"));
assert.ok(rows[3].className.includes("undone"));
assert.ok(text(5).includes("✓") && text(5).includes("Can't undo") && !text(5).includes("Undo"));
assert.ok(rows[5].byClass("sf-cant")[0].title.includes("Stop has no reverse button"));
assert.ok(text(7).includes("restarted"));
assert.ok(rows[8].byClass("sf-cant")[0].title.includes("Reopening would start a new round; open the task to do it"), rows[8].textContent);
// the form: no call, the Start form opens
const formButton = rows[6].byClass("sf-undo")[0];
formButton.click();
assert.deepStrictEqual(env.forms, ["schema-drift-note"]);
assert.strictEqual(posts.length, 0);
// the avatar mark of a held press
env.talk = {acting: false, messages: [message]};
const host = h("div"); SF.badge(host, "orders-nightly-load");
assert.strictEqual(host.byClass("hold-badge").length, 1);
assert.ok(host.byClass("hold-badge")[0].title.startsWith("Sending in 7"), host.byClass("hold-badge")[0].title);
const other = h("div"); SF.badge(other, "kb-glossary");
assert.strictEqual(other.byClass("hold-badge").length, 0);
const arch = h("div"); SF.badge(arch, "beta-build");
assert.ok(arch.byClass("hold-badge")[0].title.startsWith("Removing in 7"));
""")

    def test_undo_and_redo_make_a_plain_call_and_the_button_is_off_while_it_runs(self) -> None:
        self.run_js(r"""
const {SF, env} = boot();
const mk = (state, can) => ({id: "w:agent", role: "agent", text: "ok", layer: "super", proposals: [{kind: "action", action: "pause", ok: true, task: "kb-glossary", auto: "do", did: {status: state, said: "", at: "x", cid: "cid-9", undo: {can, due: "", via: "resume"}}}]});
const node = SF.under(mk("done", "undo"));
let button = node.byClass("sf-undo")[0];
button.click();
assert.deepStrictEqual(posts.map((p) => [p.path, p.body]), [["/api/super/undo", {cid: "cid-9", op: "undo"}]]);
button = node.byClass("sf-undo")[0];
assert.strictEqual(button.disabled, true, "off while the call runs");
button.click();
assert.strictEqual(posts.length, 1, "no second call");
posts[0].no({data: {why: "already pressed"}});
await settle();
assert.ok(node.textContent.includes("Not undone: already pressed"), node.textContent);
assert.strictEqual(node.byClass("sf-undo")[0].disabled, false);
// an answer {ok:false}
node.byClass("sf-undo")[0].click();
posts[1].ok({ok: false, why: "none"});
await settle();
assert.ok(node.textContent.includes("Not undone: none"));
// success: a fresh talk is asked for, the button stays off until the new state is drawn
node.byClass("sf-undo")[0].click();
posts[2].ok({ok: true, state: "undone"});
await settle();
assert.strictEqual(env.refreshes, 1);
assert.strictEqual(node.byClass("sf-undo")[0].disabled, true);
SF.refresh(mk("undone", "redo"));
const redo = node.byClass("sf-undo")[0];
assert.ok(redo.textContent === "Redo" && redo.disabled, "still off until settle frees it");
""")

    def test_rows_are_capped_and_a_strange_field_never_throws(self) -> None:
        self.run_js(r"""
const {SF} = boot();
const many = Array.from({length: 20}, (_, i) => ({kind: "action", action: "pause", ok: true, task: "task-" + i, auto: "do", did: {status: "done"}}));
const node = SF.under({id: "a:agent", role: "agent", text: "x", layer: "super", credits: "free", more: "many", proposals: many.concat([null, 5, "x", {kind: "pick", tasks: 7}, {auto: "do", did: 3}, {auto: "card", why: {}}])});
assert.strictEqual(node.byClass("sf-row").length, 12);
assert.ok(node.textContent.includes("and 8 more"));
assert.ok(!node.textContent.includes("NaN") && !node.textContent.includes("many tasks"));
assert.strictEqual(SF.under(null), null); assert.strictEqual(SF.under({id: 4}), null);
SF.refresh(null); SF.refresh({id: "none"}); SF.settle(null); SF.settle({messages: 4});
assert.strictEqual(SF.you(null), false); assert.strictEqual(SF.you({role: "you", text: "x"}), false);
""")

    def test_a_message_without_anything_to_show_has_a_hidden_node(self) -> None:
        self.run_js(r"""
const {SF} = boot();
const node = SF.under({id: "c:agent", role: "agent", text: "plain", layer: "code"});
assert.strictEqual(node.hidden, true);
""")

    def test_refresh_draws_again_only_when_something_changed(self) -> None:
        self.run_js(r"""
const {SF} = boot();
const before = {id: "r:agent", role: "agent", text: "x", layer: "super", credits: 1, proposals: [{kind: "action", action: "pause", ok: true, task: "a", auto: "card", why: "busy"}]};
const node = SF.under(before);
const first = node.children[1];
SF.refresh(JSON.parse(JSON.stringify(before)));
assert.strictEqual(node.children[1], first, "same data: same nodes");
const after = JSON.parse(JSON.stringify(before)); after.proposals[0].auto = "do"; after.proposals[0].did = {status: "done"};
SF.refresh(after);
assert.notStrictEqual(node.children[1], first);
assert.ok(node.textContent.includes("✓"));
""")

    def test_the_pressing_line_follows_the_talk_and_counts_the_newest_turn(self) -> None:
        self.run_js(r"""
const {SF, env} = boot();
const old = {id: "o:agent", role: "agent", text: "x", layer: "super", proposals: [{kind: "action", action: "pause", ok: true, task: "a", auto: "do", did: {status: "done"}}]};
const newest = {id: "n:agent", role: "agent", text: "y", layer: "super", proposals: [
  {kind: "action", action: "pause", ok: true, task: "b", auto: "do", did: {status: "done"}}, {kind: "action", action: "stop", ok: true, task: "c", auto: "do", did: {status: ""}}, {kind: "action", action: "stop", ok: true, task: "d", auto: "do", did: {status: ""}}]};
const a = SF.under(old), b = SF.under(newest);
env.talk = {acting: true, messages: [old, newest]};
SF.settle(env.talk);
assert.strictEqual(a.byClass("sf-acting").length, 0);
assert.strictEqual(b.byClass("sf-acting")[0].textContent, "Pressing for you… 1 / 3");
assert.strictEqual(b.hidden, false);
SF.refresh(Object.assign({}, newest, {proposals: newest.proposals.map((p) => Object.assign({}, p, {did: {status: "done"}}))}));
SF.settle(env.talk);
assert.strictEqual(b.byClass("sf-acting")[0].textContent, "Pressing for you… 3 / 3");
env.talk = {acting: false, messages: [old, newest]};
SF.settle(env.talk);
assert.strictEqual(b.byClass("sf-acting").length, 0);
""")

    def test_queued_words_are_drawn_with_an_undo_and_leave_when_sent(self) -> None:
        self.run_js(r"""
const {SF, env} = boot();
const words = {id: "q-1", role: "you", text: "Also raise the log level of daily-load-check", at: "2026-11-29T10:00:00Z", queued: true};
assert.strictEqual(SF.you(words), true);
assert.strictEqual(env.added.length, 1); assert.strictEqual(env.added[0].mine, true);
const row = env.added[0].node;
assert.ok(row.textContent.includes("Also raise the log level") && row.textContent.includes("Queued: sent when the answer is done"));
assert.strictEqual(SF.you(Object.assign({}, words)), true); assert.strictEqual(env.added.length, 1, "the same id is drawn once");
assert.strictEqual(SF.you({id: "u1", role: "you", text: "plain"}), false);
row.byClass("sf-x")[0].click();
assert.deepStrictEqual(posts.map((p) => [p.path, p.body]), [["/api/super/unqueue", {id: "q-1"}]]);
posts[0].ok({ok: true}); await settle(); await settle();
assert.strictEqual(row.parentNode, null, "taken back: the bubble is gone");
// a second one: the server says it was sent already, so the bubble goes and the talk draws the sent words
assert.strictEqual(SF.you({id: "q-2", role: "you", text: "two", queued: true}), true);
const two = env.added[1].node; two.byClass("sf-x")[0].click(); posts[1].ok({ok: false, why: "gone"}); await settle(); await settle();
assert.strictEqual(two.parentNode, null);
// a third: not listed any more once it was listed before
const holder = h("div"); SF.you({id: "q-3", role: "you", text: "three", queued: true}); const three = env.added[2].node; holder.append(three);
SF.settle({messages: [{id: "q-3", role: "you", text: "three", queued: true}]}); assert.strictEqual(three.parentNode, holder);
SF.settle({messages: [{id: "e1", role: "you", text: "three"}]}); assert.strictEqual(three.parentNode, null, "sent: the queued bubble leaves");
""")

    def test_queued_from_ask_and_the_talk_make_one_bubble(self) -> None:
        self.run_js(r"""
const {SF, env} = boot();
SF.queued({id: "q-9", text: "typed here", at: "2026-11-29T10:00:00Z"});
assert.strictEqual(env.added.length, 1);
assert.strictEqual(SF.you({id: "q-9", role: "you", text: "typed here", queued: true}), true);
assert.strictEqual(env.added.length, 1, "the talk finds the bubble and draws nothing more");
// a fresh bubble the server has not listed yet stays, a stale one goes
const holder = h("div"); holder.append(env.added[0].node);
SF.settle({messages: []}); assert.strictEqual(env.added[0].node.parentNode, holder);
""")

    def test_a_failed_unqueue_keeps_the_bubble_and_the_cross_works_again(self) -> None:
        self.run_js(r"""
const {SF, env} = boot();
SF.you({id: "q-5", role: "you", text: "five", queued: true});
const row = env.added[0].node, holder = h("div"); holder.append(row);
const x = row.byClass("sf-x")[0];
x.click(); assert.strictEqual(x.disabled, true);
posts[0].no(new Error("offline")); await settle(); await settle();
assert.strictEqual(x.disabled, false); assert.strictEqual(row.parentNode, holder);
""")

    def test_candidate_buttons_ask_again_with_the_last_words_and_the_choice(self) -> None:
        self.run_js(r"""
const {SF, env} = boot();
const message = {id: "p:agent", role: "agent", text: "Which one?", layer: "super", credits: 0.3, proposals: [{kind: "pick", ref: "login", tasks: ["fix-login-timeout", "login-page-copy-update-for-the-new-brand-wording"], ok: false, auto: "card", why: "pick"}]};
env.talk = {messages: [{id: "y0", role: "you", text: "stop the login one"}, message]};
const node = SF.under(message);
assert.ok(node.classList.contains("sf-pickonly"));
assert.strictEqual(node.byClass("sf-chip").length, 0, "no grey chip for a question the buttons answer");
const buttons = node.byClass("sf-pickbtn"); assert.strictEqual(buttons.length, 2);
buttons[1].click();
assert.deepStrictEqual(env.asked, [{body: {text: "stop the login one", picked: {ref: "login", task: "login-page-copy-update-for-the-new-brand-wording"}}, label: "stop the login one"}]);
assert.ok(node.byClass("sf-pickbtn").every((b) => b.disabled), "answered: no second press");
""")

    def test_the_quick_button_lists_the_waiting_tasks_longest_first_with_no_call(self) -> None:
        self.run_js(r"""
const {SF, env} = boot();
env.data = {items: [{task: "report-columns-cleanup", why: "question", waited_s: 180}, {task: "fix-login-timeout", why: "plan", waited_s: 2520}, {task: "daily-load-check", why: "error", since: new Date(Date.now() - 480000).toISOString()}, {why: "plan"}, null]};
const buttons = SF.quick(); assert.strictEqual(buttons.length, 1);
assert.strictEqual(buttons[0].textContent, "Who waits for me");
buttons[0].click();
assert.strictEqual(posts.length, 0); assert.strictEqual(env.asked.length, 0);
assert.strictEqual(env.added.length, 2); assert.strictEqual(env.added[0].mine, true); assert.notStrictEqual(env.added[1].mine, true);
const answer = env.added[1].node;
assert.deepStrictEqual(answer.byClass("sf-task").map((n) => n.textContent), ["fix-login-timeout", "daily-load-check", "report-columns-cleanup"]);
assert.ok(answer.textContent.includes("3 waiting for you"));
assert.strictEqual(answer.byClass("sf-mark")[0].textContent, "○ 0");
assert.strictEqual(answer.byClass("sf-mark")[0].title, "Answered by the page, no Credits.");
env.data = {items: []}; buttons[0].click();
assert.ok(env.added[3].node.textContent.includes("Nothing waits for you now."));
""")


if __name__ == "__main__":
    unittest.main()
