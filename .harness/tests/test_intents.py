"""1.9.x, step 51: one intent layer in the page, drawn from one table, and a List that draws only the rows that changed.

What is covered, in node with the real store.js, actions.js, intent.js and the row-wise part of board.js cut out by its marks (a small fake DOM, fake timers):
  - the intent is one record: a press in this page and an `accepted` event of another tab, or of the super agent, with the same cid are one record; it ends in the frame the row that carries its cid comes;
  - the six classes, one table (the page's `TABLE` and the server's `boardacts.describe` say the same), the conflicting state changes of a task, the neutral "not applied";
  - the five don'ts: the intent drawing never uses a class of a confirmed state, and keeps the confirmed state written beside the word;
  - the List: a node for each task, only a changed row is made again, order and removal and the filter.
Covered only by reading: that every button of the board calls `ACTIONS.run`/`call` with the right `act` (the table has every `act` the page code uses: `test_every_act_the_pages_use_is_in_the_table`)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import support  # noqa: F401 - the engine on sys.path

from modules.task import boardacts

WEB = Path(__file__).resolve().parents[1] / "engine" / "modules" / "task" / "web"
NODE = shutil.which("node")


def source(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


def between(text: str, start: str, end: str) -> str:
    a = text.index(start)
    return text[a:text.index(end, a)]


PRELUDE = r"""
const assert = require("assert"), fs = require("fs");
const W = process.argv[2], read = (name) => fs.readFileSync(W + "/" + name, "utf8");
const parts = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
let now = 0; const timers = [];
const fakeSet = (f, ms) => { const t = {f, at: now + ms, on: true}; timers.push(t); return t; };
const fakeClear = (t) => { if (t) t.on = false; };
const fakeEvery = (f, ms) => { const t = {f: () => { t.on = true; t.at = now + ms; f(); }, at: now + ms, on: true}; timers.push(t); return t; };
const advance = async (ms) => { const end = now + ms; for (;;) { await settle(); const next = timers.filter((t) => t.on && t.at <= end).sort((a, b) => a.at - b.at)[0]; if (!next) break; now = next.at; next.on = false; next.f(); } now = end; await settle(); };
const settle = () => new Promise((r) => setImmediate(r));
let frames = [], posts = [], calls = [], listeners = [];
const frame = async () => { await settle(); frames.splice(0).forEach((f) => f()); };
const SERVE = {wire: (path, body, signal) => new Promise((res, rej) => calls.push({path, body, signal, res, rej})), done() {}, reasons: (x) => [String(x)], start() {}, onChange() {}, busy: () => false,
  post: (path, body) => new Promise((res, rej) => posts.push({path, body, ok: res, no: (message, data) => rej(Object.assign(new Error(message), {data}))}))};
const enc = new TextEncoder();
function stream(call) {
  const waits = [], chunks = []; let ended = false;
  const reader = {read: () => new Promise((res) => { if (chunks.length) res({done: false, value: chunks.shift()}); else if (ended) res({done: true}); else waits.push(res); }), cancel() {}};
  call.res({ok: true, body: {getReader: () => reader}});
  return {feed: (obj) => { const c = enc.encode(JSON.stringify(obj) + "\n"); if (waits.length) waits.shift()({done: false, value: c}); else chunks.push(c); }};
}
// a small fake DOM: elements with children, a parent, siblings, the class list and the calls the list uses
class El {
  constructor(tag, attrs, kids) { this.tag = tag; this.attrs = attrs || {}; this.className = this.attrs.class || ""; this.children = []; this.parentNode = null; this.dataset = {}; this.title = ""; this.append(...(kids || [])); }
  get isConnected() { return true; }
  get firstChild() { return this.children[0] || null; }
  get nextSibling() { const p = this.parentNode; if (!p) return null; return p.children[p.children.indexOf(this) + 1] || null; }
  _adopt(kid) { if (kid.parentNode) kid.parentNode.children = kid.parentNode.children.filter((k) => k !== kid); kid.parentNode = this; }
  append(...kids) { for (const kid of kids.flat()) { if (kid === null || kid === undefined || kid === false) continue; const node = typeof kid === "object" ? kid : new Text(String(kid)); this._adopt(node); this.children.push(node); } }
  prepend(...kids) { for (const kid of kids.flat().reverse()) { if (!kid) continue; this._adopt(kid); this.children.unshift(kid); } }
  replaceChildren(...kids) { for (const k of this.children) k.parentNode = null; this.children = []; this.append(...kids); }
  insertBefore(node, ref) { this._adopt(node); const at = ref ? this.children.indexOf(ref) : -1; if (at < 0) this.children.push(node); else this.children.splice(at, 0, node); }
  replaceWith(node) { const p = this.parentNode; if (!p) return; if (node.parentNode) node.parentNode.children = node.parentNode.children.filter((k) => k !== node); const at = p.children.indexOf(this); p.children.splice(at, 1, node); node.parentNode = p; this.parentNode = null; }
  remove() { if (this.parentNode) this.parentNode.children = this.parentNode.children.filter((k) => k !== this); this.parentNode = null; }
  addEventListener() {} setAttribute(k, v) { this.attrs[k] = v; } getAttribute(k) { return this.attrs[k] === undefined ? null : this.attrs[k]; }
  contains(node) { for (let n = node; n; n = n.parentNode) if (n === this) return true; return false; }
  get classList() { const el = this; const list = () => el.className.split(" ").filter(Boolean); return {contains: (c) => list().includes(c), add(c) { if (!list().includes(c)) el.className = list().concat(c).join(" "); }, remove(c) { el.className = list().filter((x) => x !== c).join(" "); }, toggle(c, on) { on ? this.add(c) : this.remove(c); }}; }
  get textContent() { return this.children.map((k) => k.textContent).join(""); }
  set textContent(v) { this.children = []; this.append(v); }
  all(test, out) { out = out || []; if (test(this)) out.push(this); for (const kid of this.children) if (kid.all) kid.all(test, out); return out; }
  querySelector(sel) { const cs = sel.replace(/^\./, "").split("."); return this.all((el) => el !== this && cs.every((c) => el.classList.contains(c)))[0] || null; }
  querySelectorAll(sel) { const m = /^\.([\w-]+)(\[data-at\])?$/.exec(sel); if (!m) return []; return this.all((el) => el !== this && el.classList.contains(m[1]) && (!m[2] || el.attrs["data-at"] !== undefined)); }
}
class Text { constructor(text) { this.text = text; this.parentNode = null; } get textContent() { return this.text; } }
const h = (tag, attrs, ...kids) => new El(tag, attrs, kids);
const spinner = () => h("span", {class: "spin"});
const TEXT = {"desk.chat.copy": "Copy chat title", "desk.code.copy": "Copy", "desk.live.pending.remove": "Remove", "waits.intent.nochange": "Nothing to change.", "waits.intent.saving": "Saving…", "waits.intent.notsaved": "Not saved: {why}", "waits.intent.pausing": "Pausing…", "waits.intent.sent": "Sent: {what}", "waits.intent.waited": "waited {n} s", "waits.intent.busy": "busy", "waits.intent.notapplied": "Not applied: {why}", "board.serve.working": "Working…", "board.action.approve-action": "Approve"};
const t = (key, values) => (Object.prototype.hasOwnProperty.call(TEXT, key) ? TEXT[key] : key).replace(/\{(\w+)\}/g, (w, n) => (values && n in values ? String(values[n]) : w));
const row = (name, v, more) => Object.assign({name, v, status: "open", state: "quiet"}, more || {});
const E = {core: "hub", epoch: "e1", seq: 7, rows: [row("a", 1), row("b", 1)]};
// the real store.js, actions.js and intent.js, framed, with the page's own fakes around them
globalThis.STATEV = {take: (r) => r}; globalThis.STALE = {age: () => 0, watch: () => {}};  // common.js (1.9.2, U8): the newest state seen, the stale mark: not under test here
function boot(code) {
  const make = new Function("DATA", "SERVE", "window", "location", "setTimeout", "clearTimeout", "setInterval", "requestAnimationFrame", "addEventListener", "console", "h", "t", "TEXT", "spinner", "document", "row", "makingMarks", "assert", "parts",
    read("store.js") + "\n" + read("actions.js") + "\n" + read("intent.js") + "\nSTORE.start(DATA);\n" + code);
  const doc = {visibilityState: "visible", addEventListener() {}, querySelectorAll: (sel) => (doc.root ? doc.root.querySelectorAll(sel) : [])};
  const win = {}; win.parent = win;
  const api = make(E, SERVE, win, {origin: "http://board"}, fakeSet, fakeClear, fakeEvery, (f) => frames.push(f), (type, fn) => listeners.push({type, fn}), console, h, t, TEXT, spinner, doc, row, () => h("span", {class: "mk-st"}), assert, parts);
  return Object.assign(api, {doc});
}
"""


class IntentTests(unittest.TestCase):
    def run_js(self, code: str, body: str) -> None:
        if not NODE:
            self.skipTest("node is not installed")
        board = source("board.js")
        pieces = {"list": between(board, "  // --- the list, drawn row by row", "  function rowTops()")}
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder) / "parts.json"
            data.write_text(json.dumps(pieces), encoding="utf-8")
            file = Path(folder) / "check.js"
            file.write_text(PRELUDE + "\nconst api = boot(" + json.dumps(code) + ");\n(async () => {\n" + body + "\n})().then(() => console.log('ok'), (e) => { console.error(e); process.exit(1); });\n", encoding="utf-8")
            done = subprocess.run([NODE, str(file), str(WEB), str(data)], capture_output=True, text=True, check=False)
        if done.returncode:
            found = re.search(r"check\.js:(\d+)", done.stderr)
            lines = (PRELUDE + "\nconst api = boot(...);\n(async () => {\n" + body + "\n})()").split("\n")
            done.stderr = (lines[int(found.group(1)) - 1].strip()[:200] + "\n" if found else "") + done.stderr
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)
        self.assertIn("ok", done.stdout)

    BASIC = "return {STORE, ACTIONS, INTENT};"

    # ---- the one record ----
    def test_a_press_and_an_accepted_event_with_the_same_cid_are_one_record(self) -> None:
        self.run_js(self.BASIC, r"""
const {STORE, ACTIONS} = api;
const s = stream(calls[0]); s.feed({t: "hello", epoch: "e1", seq: 7}); await settle();
const done = ACTIONS.call("/api/act", {action: "pause", task: "a", step: "act"}, {act: "pause"});
const cid = posts[0].body.cid;
let mine = STORE.read().of("a");
assert.strictEqual(mine.length, 1); assert.deepStrictEqual([mine[0].state, mine[0].class, mine[0].look, mine[0].action, mine[0].by], ["sending", 3, "progress", "pause", "page"]);
posts[0].ok({accepted: true, cid});
s.feed({t: "ev", seq: 8, topic: "acts", state: "accepted", cid, task: "a", action: "pause", class: 3, by: "page"}); await settle();
mine = STORE.read().of("a");
assert.strictEqual(mine.length, 1);                                 // the same cid: still one record
assert.strictEqual(mine[0].state, "accepted"); assert.strictEqual(mine[0].remote, undefined);   // it is this page's own: its promise and its mark go on
let settled = false; done.then(() => { settled = true; }, () => { settled = true; }); await settle(); assert.strictEqual(settled, false);   // "accepted" ends no call
s.feed({t: "ev", seq: 9, topic: "acts", state: "done", cid, result: null}); await settle();
await done; assert.strictEqual(STORE.read().of("a")[0].state, "done"); assert.ok(STORE.read().live("a").length === 1);
s.feed({t: "ev", seq: 10, topic: "rows", put: {a: row("a", 2, {cids: [cid]})}}); await settle();
assert.strictEqual(STORE.read().of("a").length, 0);                // the row that carries the cid came: the intent is gone in the same frame
""")

    def test_an_accepted_event_of_another_tab_or_the_super_agent_puts_an_intent_from_its_own_fields(self) -> None:
        self.run_js(self.BASIC, r"""
const {STORE, ACTIONS} = api;
const s = stream(calls[0]); s.feed({t: "hello", epoch: "e1", seq: 7}); await settle();
let n = 0; STORE.watch(() => n++);
s.feed({t: "ev", seq: 8, topic: "acts", state: "accepted", cid: "c-00000000000000aa", task: "b", action: "stop", class: 3, by: "super"}); await frame();
const one = STORE.read().of("b")[0];
assert.deepStrictEqual([one.cid, one.task, one.action, one.class, one.look, one.by, one.state, one.mark, one.remote], ["c-00000000000000aa", "b", "stop", 3, "progress", "super", "accepted", true, true]);
assert.strictEqual(n, 1); assert.strictEqual(STORE.read().shadows.length, 0);       // a mark of someone else's call is no thing being made
assert.strictEqual(ACTIONS.marked("b", "stop"), true);                                // the page's buttons see it too
assert.strictEqual(STORE.rows().length, 2);                                           // and it is no row
s.feed({t: "ev", seq: 9, topic: "acts", state: "accepted", cid: "c-00000000000000aa", task: "b", action: "stop", class: 3, by: "super"}); await settle();
assert.strictEqual(STORE.read().of("b").length, 1);                                   // the same cid again: still one
s.feed({t: "ev", seq: 10, topic: "acts", state: "done", cid: "c-00000000000000aa"}); await settle();
assert.strictEqual(STORE.read().of("b")[0].state, "done");
s.feed({t: "ev", seq: 11, topic: "rows", put: {b: row("b", 2, {cids: ["c-00000000000000aa"]})}}); await settle();
assert.strictEqual(STORE.read().of("b").length, 0);                                   // ends with the row
// a failure told by an event ends another tab's intent at once (the reason is the tab that pressed)
s.feed({t: "ev", seq: 12, topic: "acts", state: "accepted", cid: "c-00000000000000bb", task: "a", action: "pause", class: 3, by: "page"}); await settle();
s.feed({t: "ev", seq: 13, topic: "acts", state: "failed", cid: "c-00000000000000bb", why: "no"}); await settle();
assert.strictEqual(STORE.read().of("a").length, 0);
// one that never ends does not stay for ever
s.feed({t: "ev", seq: 14, topic: "acts", state: "accepted", cid: "c-00000000000000cc", task: "a", action: "pause", class: 3, by: "page"}); await settle();
assert.strictEqual(STORE.read().of("a").length, 1); await advance(161000); assert.strictEqual(STORE.read().of("a").length, 0);
""")

    def test_the_reader_says_when_the_closed_tasks_are_still_loading_and_the_list_draws_no_count_then(self) -> None:
        self.run_js(self.BASIC, r"""
const {STORE} = api;
const s = stream(calls[0]); s.feed({t: "hello", epoch: "e1", seq: 7, snap: {rows: {a: row("a", 1)}, order: ["a"], extra: {partial: true}}}); await settle();
assert.strictEqual(STORE.read().partial, true);
s.feed({t: "ev", seq: 8, topic: "rows", put: {z: row("z", 1, {status: "closed"})}, extra: {partial: null}}); await settle();
assert.strictEqual(STORE.read().partial, false);
""")
        board, lobby = source("board.js"), source("lobby.js")
        self.assertIn('partial ? [t("br.closed", {n: ""})', board)  # (front-end rework) the Closed chip turns instead of a count of the closed ones
        self.assertIn('partial && name === "closed" ? ""', board)  # and the filter menu has no count for them
        self.assertIn('partialNow ? t("board.closed.loading") : closed.length', lobby)

    def test_a_message_that_did_not_apply_is_kept_with_its_words_and_a_command_only_refusal_says_something(self) -> None:
        self.run_js(self.BASIC, r"""
const {STORE, ACTIONS, INTENT} = api;
const s = stream(calls[0]); s.feed({t: "hello", epoch: "e1", seq: 7}); await settle();
const done = ACTIONS.run({path: "/api/send", body: {task: "a"}, pending: {act: "send", task: "a", text: "my words", uid: "u1"}}); const caught = done.catch((e) => e);
posts[0].ok({accepted: true, cid: posts[0].body.cid}); await settle();
s.feed({t: "ev", seq: 8, topic: "acts", state: "not-applied", cid: posts[0].body.cid, why: "The chat changed.", fallback: "my words"}); await settle();
const e = await caught; assert.ok(e.notApplied); assert.strictEqual(e.data.fallback, "my words");     // the server's fallback comes with the refusal
const item = STORE.read().shadows[0];
assert.deepStrictEqual([item.state, item.text], ["failed", "my words"]);                           // never dropped: the bubble stays with its words (and Retry), the text is not lost
await advance(7000); assert.strictEqual(STORE.read().shadows.length, 1);
assert.strictEqual(INTENT.firstSentence("`harness task resume --task a`"), "Nothing to change.");
""")

    def test_a_clock_of_the_list_counts_on_between_the_events(self) -> None:
        common = source("common.js")
        piece = between(common, "let liveClockTimer = 0;", "function waitText(row) {")
        clock = between(common, "function clock(seconds) {", "\n}\n") + "\n}\n"
        self.run_js("const clock = (s) => Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0');\n" + piece + "\nreturn {liveClock, tickLiveClocks, hold: () => liveClockTimer};", r"""
const {liveClock, tickLiveClocks, hold} = api;
const realNow = Date.now; let clock_ = 5000000; Date.now = () => clock_;
const node = liveClock(125); api.doc.root = h("div", null, node);
assert.strictEqual(node.textContent, "2:05");
clock_ += 40000;                                                           // 40 s pass and the hub says nothing
tickLiveClocks(); assert.strictEqual(node.textContent, "2:45");
node.remove(); api.doc.root = h("div"); tickLiveClocks(); assert.strictEqual(hold(), 0);   // no clock on the page: the timer stops itself
Date.now = realNow;
""")
        board = source("board.js")
        self.assertIn("liveClock(row.waited_s, true)", board)  # (front-end rework) the short form of the row
        self.assertIn("liveClock(row.unheld_s)", common)

    def test_words_that_did_not_apply_stay_in_the_closed_layout_with_a_copy(self) -> None:
        desk = source("desk.js")
        piece = between(desk, "  function unsentNotes() {", "  function livePlain() {")
        self.run_js("const desk = {name: 'a', past: false}, saved = false, copyCommand = () => {};\n" + piece + "\nreturn {STORE, ACTIONS, unsentNotes};", r"""
const {STORE, ACTIONS, unsentNotes} = api;
const s = stream(calls[0]); s.feed({t: "hello", epoch: "e1", seq: 7}); await settle();
assert.strictEqual(unsentNotes(), null);
const done = ACTIONS.run({path: "/api/send", body: {task: "a"}, pending: {act: "send", task: "a", text: "the words I typed", uid: "u1"}}); const caught = done.catch((e) => e);
posts[0].ok({accepted: true, cid: posts[0].body.cid}); await settle();
s.feed({t: "ev", seq: 8, topic: "acts", state: "not-applied", cid: posts[0].body.cid, why: "The task is closed. Open it again to go on."}); await settle(); await caught;
const notes = unsentNotes();                                                // the page is in the closed layout: this is what it draws
assert.strictEqual(notes.length, 1);
assert.ok(notes[0].textContent.includes("Not applied: The task is closed.")); assert.ok(notes[0].textContent.includes("the words I typed"));
assert.ok(notes[0].all((e) => e.tag === "button").map((e) => e.textContent).join() === "Copy,Remove");
""")

    def test_while_the_closed_tasks_load_no_task_yet_is_not_no_task(self) -> None:
        board, lobby = source("board.js"), source("lobby.js")
        self.assertIn('(partial ? empty("idle", t("board.closed.loading")) : firstTask())', board)
        self.assertIn("&& !partialNow", lobby)
        self.assertIn('loading ? "loading"', lobby)
        self.assertIn("if (error && error.notApplied) return;", source("serve.js"))  # no second code window for a refusal that retrying will not change

    def test_a_whole_picture_lets_go_of_what_another_page_was_doing(self) -> None:
        self.run_js(self.BASIC, r"""
const {STORE} = api;
const s = stream(calls[0]); s.feed({t: "hello", epoch: "e1", seq: 7}); await settle();
s.feed({t: "ev", seq: 8, topic: "acts", state: "accepted", cid: "c-00000000000000aa", task: "a", action: "pause", class: 3, by: "page"}); await settle();
assert.strictEqual(STORE.read().of("a").length, 1);
s.feed({t: "hello", epoch: "e1", seq: 20, snap: {rows: {a: row("a", 3), b: row("b", 1)}, order: ["a", "b"]}}); await settle();   // after a gap: the end of that call may have been missed
assert.strictEqual(STORE.read().of("a").length, 0);
""")

    def test_read_gives_the_same_objects_until_something_changes_and_the_one_list_of_beings_created(self) -> None:
        self.run_js(self.BASIC, r"""
const {STORE, ACTIONS} = api;
const first = STORE.read(); assert.strictEqual(STORE.read(), first); assert.strictEqual(first.rows[0], STORE.rows()[0]);
ACTIONS.run({path: "/api/create", body: {name: "n"}, pending: {name: "n", kind: "dev", act: "create", since: "t"}});
const cid = posts[0].body.cid, after = STORE.read();
assert.notStrictEqual(after, first); assert.strictEqual(after.rows[0], first.rows[0]);   // a row that did not change is the same object: a view can compare them
assert.strictEqual(after.shadows.length, 1);
let making = after.making([]); assert.deepStrictEqual(making.map((m) => [m.name, m.stage, m.pending, m.cid]), [["n", "asking", true, cid]]);
making = after.making([{name: "n", cid, stage: "sent"}]); assert.strictEqual(making.length, 1);               // the server lists it: not twice
assert.strictEqual(STORE.read().making().length, 1);                                                          // the store's own list of the server's `making` is empty: the local one shows
""")

    def test_not_applied_is_a_neutral_end_the_call_goes_on_as_after_a_success_and_the_line_fades(self) -> None:
        self.run_js(self.BASIC, r"""
const {STORE, ACTIONS, INTENT} = api;
const s = stream(calls[0]); s.feed({t: "hello", epoch: "e1", seq: 7}); await settle();
const done = ACTIONS.call("/api/act", {action: "pause", task: "a", step: "act"}, {act: "pause"}); const seen = done.then(() => null, (e) => e);
const cid = posts[0].body.cid; posts[0].ok({accepted: true, cid}); await settle();
s.feed({t: "ev", seq: 8, topic: "acts", state: "not-applied", cid, why: "a is already paused. To go on: `harness task resume --task a`."}); await settle();
const refused = await seen;                                   // never a success: a caller must not read it as saved or sent, and keeps what the person typed
assert.ok(refused && refused.notApplied === true && refused.quiet === true); assert.strictEqual(refused.message, "a is already paused.");
assert.strictEqual(STORE.read().of("a").length, 1);                                       // the intent stays for its neutral line
const item = STORE.read().of("a")[0];
assert.strictEqual(item.state, "not-applied"); assert.ok(item.why.includes("harness task resume"));        // the store keeps the server's words whole
assert.strictEqual(STORE.read().live("a").length, 0);                                   // it holds nothing any more: the buttons are free
assert.strictEqual(ACTIONS.conflicts("a", "resume"), false);
const line = INTENT.beside("a");
assert.strictEqual(line.textContent, "Not applied: a is already paused.");                  // the board shows the first sentence: a command text is never words on the board
assert.ok(line.all((e) => e.classList.contains("not-applied")).length === 1);
assert.ok(!/\b(bad|failed)\b/.test(line.all((e) => true).map((e) => e.className).join(" ")));   // not the red of a failure
await advance(6100); assert.strictEqual(STORE.read().of("a").length, 0);                // it goes by itself
""")

    def test_failed_stays_red_in_the_store_only_for_a_press_of_this_page(self) -> None:
        self.run_js(self.BASIC, r"""
const {STORE, ACTIONS} = api;
const s = stream(calls[0]); s.feed({t: "hello", epoch: "e1", seq: 7}); await settle();
const done = ACTIONS.run({path: "/api/send", body: {task: "a"}, pending: {act: "send", task: "a", text: "hi"}}); const caught = done.catch((e) => e);
posts[0].ok({accepted: true, cid: posts[0].body.cid}); await settle();
s.feed({t: "ev", seq: 8, topic: "acts", state: "failed", cid: posts[0].body.cid, why: "busy"}); await settle();
assert.match((await caught).message, /busy/);
const item = STORE.read().shadows[0]; assert.deepStrictEqual([item.state, item.why, item.class], ["failed", "busy", 1]);
assert.strictEqual(STORE.read().live("a").length, 0);
""")

    # ---- the classes and the conflicts ----
    def test_the_table_gives_the_class_and_conflicting_state_changes_of_a_task_are_held_off(self) -> None:
        self.run_js(self.BASIC, r"""
const {STORE, ACTIONS, INTENT} = api;
ACTIONS.setHold(false);                                              // the board's policy is hold 0: a decision is worked out at once (a held one is the next tests')
assert.deepStrictEqual(["create", "title", "pause", "approve", "archive", "nothing-known"].map((a) => ACTIONS.classOf(a)), [1, 2, 3, 4, 5, 3]);
assert.deepStrictEqual([ACTIONS.classOf("draft", {op: "add"}), ACTIONS.classOf("draft", {op: "edit"}), ACTIONS.classOf("draft", {op: "delete"}), ACTIONS.classOf("file", {op: "delete"})], [1, 2, 5, 5]);
assert.strictEqual(ACTIONS.conflicts("a", "resume"), false);
ACTIONS.call("/api/act", {action: "pause", task: "a", step: "act"}, {act: "pause"});
assert.strictEqual(ACTIONS.conflicts("a", "resume"), true);     // pausing: Resume cannot be pressed
assert.strictEqual(ACTIONS.conflicts("a", "close"), true);
assert.strictEqual(ACTIONS.conflicts("b", "resume"), false);    // another task goes on
assert.strictEqual(ACTIONS.conflicts("a", "steer"), false);     // what does not conflict goes on: speaking to the agent, a decision, one's own settings
assert.strictEqual(ACTIONS.conflicts("a", "approve"), false);
assert.strictEqual(ACTIONS.conflicts("a", "title"), false);
assert.strictEqual(INTENT.held("a", "resume"), true);
""")

    def test_every_act_the_pages_use_is_in_the_table(self) -> None:
        text = "\n".join(path.read_text(encoding="utf-8") for path in WEB.glob("*.js"))
        acts = set(re.findall(r'[{,]\s*act: "([^"]+)"', text))
        table = source("actions.js")
        body = between(table, "  const TABLE = {", "  // A class and the word of an action.")
        known = set(re.findall(r'(?:^|[\s,{])"?([a-z][a-z -]*)"?: \{cls:', body))
        # acts named by a variable (a button's own action name) are the actions of `/api/act`, the table has every one of them
        self.assertEqual(sorted(acts - known), [], "acts used by a page and missing in the table")
        for act in boardacts.CLASS_OF_ACT:
            self.assertIn(boardacts.CLASS_OF_ACT[act][0], known, act)

    def test_every_word_of_the_table_and_every_text_of_the_looks_is_in_both_languages(self) -> None:
        words = set(re.findall(r'word: "([a-z]+)"', between(source("actions.js"), "  const TABLE = {", "  // A class and the word of an action.")))
        used = {"waits.intent." + word for word in words} | set(re.findall(r'"(waits\.intent\.[a-z.]+)"', source("intent.js"))) | {"waits.intent.conflict"}
        self.assertTrue(words >= {"pausing", "resuming", "stopping", "closing", "reopening", "accepting", "archiving", "removing"}, words)
        for language in ("en", "zh"):
            table = json.loads((WEB.parents[2] / "core" / f"messages.{language}.json").read_text(encoding="utf-8"))
            for key in sorted(used):
                self.assertTrue(str(table.get(key, "")).strip(), (key, language))
            self.assertIn("acts.lost", table)
        self.assertIn('"acts."', (WEB.parent / "taskhtml.py").read_text(encoding="utf-8"))  # the page's text table carries the prefix of `acts.lost` (it was shown as its key before)

    def test_the_servers_classes_are_the_pages_classes(self) -> None:
        if not NODE:
            self.skipTest("node is not installed")
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "table.js"
            file.write_text("const fs = require('fs'); const src = fs.readFileSync(process.argv[2] + '/actions.js', 'utf8');\n"
                            "const make = new Function('DATA', 'SERVE', 'STORE', 'document', 'crypto', 'setTimeout', 'clearTimeout', 't', src.replace(/^\"use strict\";/m, '') + '\\nreturn ACTIONS;');\n"
                            "const A = make({}, {}, undefined, undefined, undefined, setTimeout, clearTimeout, (k) => k);\n"
                            "const out = {}; for (const [act, entry] of Object.entries(A.table)) out[act] = typeof entry.cls === 'function' ? {draft: ['add', 'edit', 'use', 'delete'].map((op) => [op, entry.cls({op})]), file: ['write', 'file', 'folder', 'rename', 'delete'].map((op) => [op, entry.cls({op})])}[act] : entry.cls;\n"
                            "console.log(JSON.stringify(out));\n", encoding="utf-8")
            done = subprocess.run([NODE, str(file), str(WEB)], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        page = json.loads(done.stdout)
        pairs = list(boardacts.CLASS_OF_ACT.values()) + list(boardacts.CLASS_OF_PATH.values())
        for act, cls in pairs:
            self.assertEqual(page.get(act), cls, act)
        for op, cls in page["draft"]:
            self.assertEqual(boardacts.describe("/api/draft", {"op": op}), ("draft", cls), op)
        for op, cls in page["file"]:
            self.assertEqual(boardacts.describe("/api/fileop", {"op": op}), ("file", cls), op)

    # ---- the three looks, the five don'ts ----
    def test_the_intent_drawing_keeps_the_confirmed_state_and_never_uses_the_classes_of_one(self) -> None:
        text = re.sub(r"//[^\n]*", "", source("intent.js"))
        used = set()
        for found in re.findall(r'class: "([^"]+)"', text):
            used.update(found.split())
        confirmed = {"good", "hot", "run", "idle", "lost", "tag", "long", "starting", "closed", "working", "waiting", "paused"}  # the classes of a confirmed state (common.js `stateTag`, list.css, status.css)
        self.assertEqual(used & confirmed, set(), used)
        self.assertNotIn("stateTag", text)  # it takes the confirmed tag it is given; it makes none
        self.run_js(self.BASIC, r"""
const {STORE, ACTIONS, INTENT} = api;
ACTIONS.setHold(false);                                              // hold 0: the old look of a change on its way; the held look has its own tests (test_decide_hold)
const s = stream(calls[0]); s.feed({t: "hello", epoch: "e1", seq: 7}); await settle();
const old = h("span", {class: "tag hot long"}, "Waits for you");
assert.strictEqual(INTENT.wrap(old, "a"), old);                          // nothing on its way: the confirmed tag as it is
ACTIONS.call("/api/act", {action: "pause", task: "a", step: "act"}, {act: "pause"});
const wrapped = INTENT.wrap(old, "a");
assert.ok(wrapped.classList.contains("intent-state"));
assert.strictEqual(wrapped.firstChild.firstChild, old);                  // the old state is still written, whole, inside (dimmed by css)
assert.strictEqual(old.textContent, "Waits for you"); assert.strictEqual(old.className, "tag hot long");
const word = wrapped.querySelector("intent-word"); assert.strictEqual(word.textContent, "Pausing…");
const all = wrapped.all((e) => e !== wrapped && e !== old && !old.contains(e)).map((e) => e.className).join(" ");
assert.ok(!/\b(good|hot|run|idle|lost|tag)\b/.test(all), all);            // nothing of the new drawing looks confirmed
assert.strictEqual(STORE.rows()[0].state, "quiet");                       // and the row is the confirmed one: no state word swapped, no count moved
""")

    def test_after_five_seconds_the_wait_shows_and_after_thirty_the_board_is_busy(self) -> None:
        self.run_js(self.BASIC, r"""
const {STORE, ACTIONS, INTENT} = api;
const realNow = Date.now; let clock = 1000000; Date.now = () => clock;
ACTIONS.call("/api/act", {action: "pause", task: "a", step: "act"}, {act: "pause"});
const item = STORE.read().of("a")[0];
const node = INTENT.progress(item); api.doc.root = h("div", null, node);
assert.strictEqual(node.querySelector("intent-wait").textContent, "");
clock += 6000; assert.strictEqual(INTENT.progress(item).querySelector("intent-wait").textContent, "waited 6 s");
assert.strictEqual(INTENT.progress(item).querySelector("intent-busy").textContent, "");
clock += 30000; assert.strictEqual(INTENT.progress(item).querySelector("intent-busy").textContent, "busy");
await advance(1100);                                                       // the one clock of the page moves the node that is on it
assert.strictEqual(node.querySelector("intent-busy").textContent, "busy"); assert.strictEqual(node.querySelector("intent-wait").textContent, "waited 36 s");
Date.now = realNow;
""")

    def test_a_decision_card_shrinks_to_one_line_and_opens_again_when_the_decision_is_refused(self) -> None:
        self.run_js(self.BASIC, r"""
const {STORE, ACTIONS, INTENT} = api;
const card = h("section", {class: "tk-call"}, h("div", null, "the call"), h("button", null, "Approve"));
INTENT.collapse(card, "a", "approve", "X1"); assert.strictEqual(card.classList.contains("is-sent"), false);
// 1.9.4 (D7): the board looks at the typed code first (step "check", nothing used up); while it does, the card does not move
const wrong = ACTIONS.call("/api/act", {action: "approve-action", task: "a", code: "X1"}, {act: "approve", key: "X1"});
assert.strictEqual(posts[0].body.step, "check");
INTENT.collapse(card, "a", "approve", "X1"); assert.strictEqual(card.classList.contains("is-sent"), false);
posts[0].no("wrong code", {wrong: true}); await assert.rejects(wrong, /wrong code/);
INTENT.collapse(card, "a", "approve", "X1"); assert.strictEqual(card.classList.contains("is-sent"), false); assert.strictEqual(posts.length, 1);  // a wrong code: no stamp, no second call
// the right code: once the check passed, the decision is on its way and the card (drawn again by its view, as desk.js does) is one line
const done = ACTIONS.call("/api/act", {action: "approve-action", task: "a", code: "X1"}, {act: "approve", key: "X1"});
assert.strictEqual(posts[1].body.step, "check"); posts[1].ok({}); await settle(); await settle();
INTENT.collapse(card, "a", "approve", "X1");
assert.ok(card.classList.contains("is-sent")); assert.strictEqual(card.firstChild.querySelector("intent-word").textContent, "Sent: Approve");
INTENT.collapse(card, "a", "approve", "X1"); assert.strictEqual(card.all((e) => e.classList.contains("sent")).length, 1);   // not twice
INTENT.collapse(card, "a", "approve", "OTHER"); assert.strictEqual(card.classList.contains("is-sent"), false);               // another call's card is not this one
INTENT.collapse(card, "a", "approve", "X1");
posts[2].no("not the code", {}); await assert.rejects(done, /not the code/);
INTENT.collapse(card, "a", "approve", "X1"); assert.strictEqual(card.classList.contains("is-sent"), false); assert.strictEqual(card.firstChild.textContent, "the call");
""")

    def test_class_two_shows_saving_beside_the_control_and_undoes_a_choice_but_never_a_typed_text(self) -> None:
        self.run_js(self.BASIC, r"""
const {INTENT} = api;
const host = h("label"); const select = h("select"); select.value = "new"; host.append(select);
let end, fail; const p = new Promise((res, rej) => { end = res; fail = rej; });
let undone = 0; INTENT.saving(select, p, () => { undone++; select.value = "old"; });
assert.strictEqual(host.children.length, 2); assert.strictEqual(host.children[1].textContent, "Saving…");   // the new value stays, "Saving…" stands beside it
end(); await settle(); await settle(); assert.strictEqual(host.children.length, 1); assert.strictEqual(undone, 0);
const box = h("div"); const input = h("input"); input.value = "my typed name"; box.append(input);
const q = Promise.reject(Object.assign(new Error("Name too long. Cut it."), {data: {}})); q.catch(() => {});
INTENT.saving(input, q, null); await settle(); await settle();
assert.strictEqual(input.value, "my typed name");                                  // a typed text is left where it is
assert.strictEqual(box.children[1].textContent, "Not saved: Name too long.");
const r = Promise.reject(new Error("refused")); r.catch(() => {}); INTENT.saving(select, r, () => { undone++; select.value = "old"; }); await settle(); await settle();
assert.strictEqual(undone, 1); assert.strictEqual(select.value, "old");           // a choice goes back to the value the board holds
""")

    def test_the_gaps_of_round_two_are_wired(self) -> None:
        text = {name: re.sub(r"//[^\n]*", "", source(name)) for name in ("readyui.js", "run.js", "serve.js", "task.js", "super.js", "desk.js")}
        for name in ("readyui.js", "run.js", "serve.js", "task.js"):
            self.assertIn("INTENT.where(", text[name], name)  # class 6: gh sign-in and doctor, run script, pair, export
        self.assertEqual(text["super.js"].count("ACTIONS.conflicts("), 2)  # the mate menu's Stop and the act cards
        self.assertIn("INTENT.saving(", text["desk.js"])
        self.assertIn('kinds.has("all") ? 0 : Math.max(0, 5000', text["desk.js"])  # `v` changed: at once; only the mark: every 5 s

    def test_progress_where_the_answer_will_appear_ends_with_the_answer(self) -> None:
        self.run_js(self.BASIC, r"""
const {INTENT} = api;
const host = h("div"); let end; const p = new Promise((r) => { end = r; });
INTENT.where(host, p, "Testing…");
assert.strictEqual(host.querySelector("intent-word").textContent, "Testing…");
end(1); await settle(); await settle(); assert.strictEqual(host.children.length, 0);
""")

    # ---- the List ----
    # (front-end rework) one list: group heads and rows in one box (board.js drawList). The fakes put every shown row in the Working group, so the box holds its head and then the rows.
    LIST = r"""
let rows = [], making = [], hidden = 0, partial = false, mode = "list", archiveTo = "", current = false, counts = {line: 0, making: 0, slide: 0, tops: 0};
const selected = new Set(), canArchive = false, DATA = {serve: {}};
const STALE = {age: () => 0, watch: () => {}};  // common.js (1.9.2, F7): the stale mark; not under test here
const listBox = h("div", {class: "br-list"});
let view = {f: "all", sf: "", kind: "", query: "", closedOpen: false, select: false};
let shown = [], makers = [];
const paintStamp = () => {}, firstTask = () => h("div", {class: "first-task"}), makingRows = () => makers, figures = () => null;
const justToast = () => {}, justNow = () => ({}), justLine = (row) => line(row);  // 1.9.2 (F5): the Just made group and its toast; not under test here (the stage 5 merge left the fake without them)
const grouped = () => ({just: [], needs: [], work: shown, rest: [], closed: []}), narrowed = () => false, waitsNow = () => false, makingInfo = (item) => ({stage: item.stage || "asking"});
const empty = () => h("div", {class: "br-empty"}), newTaskButton = () => null, clearAll = () => {}, drawControls = () => {};
const groupHead = (key, n) => h("div", {class: "gh"}, key), closedHead = (n) => h("div", {class: "gh closed-h"});
const line = (row) => { counts.line++; return h("div", {class: "r-" + row.name, "data-name": row.name}, row.name + ":" + row.v); };
const makingLine = (item) => { counts.making++; return h("div", {class: "making"}, item.name); };
const rowTops = () => { counts.tops++; return new Map([["x", 1]]); };
const slide = () => { counts.slide++; };
const stored = () => true; const INTENT_SIGS = {}; const INTENT = {sigOf: (name) => INTENT_SIGS[name] || ""};
const window = {addEventListener() {}};
const still = true;
"""

    def run_js_list(self, body: str) -> None:
        if not NODE:
            self.skipTest("node is not installed")
        board = source("board.js")
        piece = between(board, "  // --- the list, drawn row by row", "  function rowTops()")
        code = self.LIST + piece + "\nreturn {drawTable: drawList, tableBox: listBox, counts, set(next) { if ('rows' in next) rows = next.rows; if ('shown' in next) shown = next.shown; if ('makers' in next) makers = next.makers; if ('making' in next) making = next.making; }, sigs: INTENT_SIGS, getKept: () => kept};\n"
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "check.js"
            file.write_text(PRELUDE.split("// the real store.js")[0] + "\nconst listPage = new Function('h', 't', " + json.dumps(code) + ");\n(async () => {\nconst page = listPage(h, t);\n" + body + "\n})().then(() => console.log('ok'), (e) => { console.error(e); process.exit(1); });\n", encoding="utf-8")
            data = Path(folder) / "parts.json"
            data.write_text("{}", encoding="utf-8")
            done = subprocess.run([NODE, str(file), str(WEB), str(data)], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)
        self.assertIn("ok", done.stdout)

    def test_the_list_makes_a_row_again_only_when_it_changed(self) -> None:
        self.run_js_list(r"""
const R = (n, v) => row(n, v);
const names = () => page.tableBox.children.slice(1).map((n) => n.attrs["data-name"] || n.textContent);
const nodes = () => page.tableBox.children.slice(1);
const all = [R("a", 1), R("b", 1), R("c", 1)];
page.set({rows: all, shown: all}); page.drawTable();
assert.deepStrictEqual(names(), ["a", "b", "c"]); assert.strictEqual(page.counts.line, 3);
const before = nodes();
page.drawTable(); assert.strictEqual(page.counts.line, 3);                 // nothing changed: nothing made again, nothing measured
assert.strictEqual(page.counts.tops, 1);                                   // (the first draw, when the rows came, measured once)
const two = [all[0], R("b", 2), all[2]];                                  // the store keeps the object of a row that did not change
page.set({rows: two, shown: two}); page.drawTable();
assert.strictEqual(page.counts.line, 4);                                   // one row changed: one row made
assert.strictEqual(nodes()[0], before[0]); assert.strictEqual(nodes()[2], before[2]); assert.notStrictEqual(nodes()[1], before[1]);
assert.strictEqual(nodes()[1].textContent, "b:2"); assert.strictEqual(page.counts.tops, 1);   // a change inside a row measures nothing
// the intents of a row are part of its signature
page.sigs.a = "c-1:sending:3"; page.drawTable(); assert.strictEqual(page.counts.line, 5); assert.notStrictEqual(nodes()[0], before[0]); page.drawTable(); assert.strictEqual(page.counts.line, 5);
""")

    def test_with_two_hundred_tasks_one_event_makes_one_row_and_measures_nothing(self) -> None:
        self.run_js_list(r"""
const all = Array.from({length: 200}, (_, n) => row("t" + n, 1));
page.set({rows: all, shown: all}); page.drawTable();
assert.strictEqual(page.counts.line, 200);
const tops = page.counts.tops;
for (let n = 0; n < 10; n++) { const next = all.slice(); next[n * 7] = row("t" + n * 7, 2); page.set({rows: next, shown: next}); page.drawTable(); all.splice(0, all.length, ...next); }
assert.strictEqual(page.counts.line, 210);          // ten events, one row each: not 2000
assert.strictEqual(page.counts.tops, tops);         // and no row measured: nothing came, went or moved
""")

    def test_a_long_list_measures_and_slides_nothing_on_a_reorder_or_a_removal_and_is_quick(self) -> None:
        self.run_js_list(r"""
const all = Array.from({length: 200}, (_, n) => row("t" + n, 1));
page.set({rows: all, shown: all}); page.drawTable();
const tops = page.counts.tops, slides = page.counts.slide;
const moved = all.slice(); moved.unshift(moved.pop());                       // the last task goes first
let at = process.hrtime.bigint(); page.set({shown: moved}); page.drawTable(); const reorder = Number(process.hrtime.bigint() - at) / 1e6;
const fewer = moved.slice(5); at = process.hrtime.bigint(); page.set({shown: fewer}); page.drawTable(); const removal = Number(process.hrtime.bigint() - at) / 1e6;
assert.strictEqual(page.counts.tops, tops); assert.strictEqual(page.counts.slide, slides);   // no measuring of 200 rows
assert.strictEqual(page.tableBox.children.length, 196); assert.strictEqual(page.counts.line, 200);
assert.ok(reorder < 100 && removal < 100, reorder + " " + removal);
""")

    def test_a_change_of_the_time_fields_only_makes_the_row_again(self) -> None:
        self.run_js_list(r"""
const a = row("a", 1, {waited_s: 10}), b = row("b", 1);
page.set({rows: [a, b], shown: [a, b]}); page.drawTable(); assert.strictEqual(page.counts.line, 2);
const a2 = Object.assign({}, a, {waited_s: 40});                                  // same `v`, a new waited_s: the hub's clock fields
page.set({rows: [a2, b], shown: [a2, b]}); page.drawTable(); assert.strictEqual(page.counts.line, 3);
page.drawTable(); assert.strictEqual(page.counts.line, 3);                          // and the same objects again make nothing
""")

    def test_the_list_moves_rows_only_when_the_order_changed_and_drops_a_row_that_left(self) -> None:
        self.run_js_list(r"""
const R = (n, v) => row(n, v);
const order = () => page.tableBox.children.slice(1).map((n) => n.attrs["data-name"] || n.textContent).join(",");
const nodes = () => page.tableBox.children.slice(1);
const a = R("a", 1), b = R("b", 1), c = R("c", 1), d = R("d", 1);
page.set({rows: [a, b, c, d], shown: [a, b, c, d]}); page.drawTable();
const was = {}; for (const n of nodes()) was[n.attrs["data-name"]] = n;
const tops = page.counts.tops, slides = page.counts.slide;
page.set({shown: [d, a, b, c]}); page.drawTable();                         // the order changed: the same nodes, in the new order
assert.strictEqual(order(), "d,a,b,c"); for (const n of nodes()) assert.strictEqual(n, was[n.attrs["data-name"]]);
assert.strictEqual(page.counts.line, 4); assert.strictEqual(page.counts.tops, tops + 1); assert.strictEqual(page.counts.slide, slides + 1);   // the rows are measured, and slide, only now
page.set({shown: [a, c]}); page.drawTable();                               // the filter: two rows left the list
assert.strictEqual(order(), "a,c"); assert.strictEqual(nodes()[0], was.a); assert.ok(!page.getKept().has("row:b") && !page.getKept().has("row:d"));
page.set({shown: [a, b, c]}); page.drawTable();                            // a filter taken off: the rows come back (made again, in their place)
assert.strictEqual(order(), "a,b,c"); assert.strictEqual(page.counts.line, 5);
page.set({shown: [], makers: [{name: "new-one", stage: "asking"}]}); page.drawTable();   // only a task being created
assert.strictEqual(order(), "new-one"); assert.strictEqual(page.counts.making, 1);
page.set({shown: [a], makers: [{name: "new-one", stage: "asking"}]}); page.drawTable();   // the entry first, then the row
assert.strictEqual(order(), "new-one,a"); assert.strictEqual(page.counts.making, 1);
page.set({rows: [], shown: [], makers: [], making: []}); page.drawTable();               // no task at all: the first-task block, no table
assert.ok(page.tableBox.firstChild.classList.contains("first-task")); assert.deepStrictEqual([...page.getKept().keys()], ["empty:first"]);   // no row kept: only the empty state
page.set({rows: [a], shown: [a]}); page.drawTable(); assert.strictEqual(order(), "a");     // and a table again
""")

    def test_no_view_merges_the_intents_into_the_rows_by_itself(self) -> None:
        """One reader (`STORE.read`): the List, the Lobby, the Super avatars, Live and the task page's header take the confirmed rows and the intents from it. Nothing outside the store lists the rows by itself
        or puts a pending item into a list."""
        for path in sorted(WEB.glob("*.js")):
            if path.name == "store.js":
                continue
            text = re.sub(r"//[^\n]*", "", path.read_text(encoding="utf-8"))
            self.assertNotIn("STORE.rows()", text, path.name)
            self.assertNotIn("madeOf(", text, path.name)
        self.assertIn("STORE.read().making(", source("super.js"))
        self.assertIn("STORE.read()", source("board.js"))
        self.assertIn("STORE.read().shadows", source("live.js"))
        for name in ("lobby.js", "desk.js", "common.js"):
            self.assertIn("INTENT.", source(name), name)

    def test_only_the_view_that_is_shown_is_drawn(self) -> None:
        # (front-end rework) one list: it is drawn only while it is shown (not under the Super view); a change meanwhile marks it old and it is drawn when the person comes back
        board = source("board.js")
        view = between(board, "  function drawView() {", "  function drawMode()")
        self.assertIn('if (mode !== "list" || !listOld) return;', view)
        self.assertIn("drawView();", between(board, "  function drawMode()", "  const top = "))
        self.assertNotIn("lobby.update(", board)
        self.assertNotRegex(re.sub(r"//[^\n]*", "", between(board, "  function draw() {", "  function drawView")), r"drawList|drawTable")


if __name__ == "__main__":
    unittest.main()
