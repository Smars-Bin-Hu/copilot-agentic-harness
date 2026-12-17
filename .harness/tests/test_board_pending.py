"""The person's own acts are drawn before the server answers (1.9.x): a new task is a "Being created" row in the List and the Lobby from the press, a message is a "You" bubble in Live from the press.
Nothing unconfirmed is ever drawn as confirmed: a failed answer turns it red with the server's reason, Retry and Remove, and what was typed is not lost. With the store off, none of this runs.
The page scripts need a whole page, so the pieces that carry the behaviour are cut out of the source by their marks and run in node with the real store.js and actions.js and fakes around them
(a fake SERVE whose posts wait for the test, a fake clock of frames, a small fake DOM). Covered only by reading: that the real pages call these pieces from their buttons (the press handlers are cut too)."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import support  # noqa: F401 - the engine on sys.path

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
let frames = [], posts = [], listeners = [];
const settle = () => new Promise((r) => setImmediate(r));
const frame = async () => { await settle(); frames.splice(0).forEach((f) => f()); };
const SERVE = {
  wire: () => new Promise(() => {}), waiting: () => () => {}, head: () => ({node: h("div"), x: h("button")}), foot: () => h("div"), doneCalls: 0, done() { SERVE.doneCalls++; }, reasons: (text) => [String(text)], start() {}, onChange() {}, busy: () => false,
  post: (path, body) => new Promise((res, rej) => posts.push({path, body, ok: res, no: (message, data) => rej(Object.assign(new Error(message), {data}))})),
};
// a small fake DOM: enough to find a button by its class and press it
class El {
  constructor(tag, attrs, kids) { this.tag = tag; this.attrs = attrs || {}; this.className = this.attrs.class || ""; this.hidden = "hidden" in this.attrs; this.children = []; this.parentNode = null; this.listeners = {}; this.dataset = {}; this.title = this.attrs.title || ""; this.value = ""; this.append(...kids); }
  append(...kids) { for (const kid of kids.flat()) { if (kid === null || kid === undefined || kid === false) continue; const node = typeof kid === "object" ? kid : {text: String(kid), children: [], parentNode: null}; if (node.parentNode) node.parentNode.children = node.parentNode.children.filter((k) => k !== node); node.parentNode = this; this.children.push(node); } }
  replaceChildren(...kids) { this.children = []; this.append(...kids); }
  remove() { if (this.parentNode) this.parentNode.children = this.parentNode.children.filter((k) => k !== this); this.parentNode = null; }
  addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
  click() { for (const fn of this.listeners.click || []) fn({stopPropagation() {}}); }
  setAttribute() {}
  get textContent() { return this.text !== undefined ? this.text : this.children.map((k) => (k.textContent !== undefined ? k.textContent : k.text)).join(""); }
  set textContent(value) { this.children = []; this.text = undefined; this.append(value); }
  get lastChild() { return this.children[this.children.length - 1]; }
  get classList() { const el = this; return {add(c) { el.className = (el.className + " " + c).trim(); }, remove(c) { el.className = el.className.split(" ").filter((x) => x !== c).join(" "); }, toggle(c, on) { el.classList.remove(c); if (on) el.classList.add(c); }, contains: (c) => el.className.split(" ").includes(c)}; }
  all(test, out) { out = out || []; if (test(this)) out.push(this); for (const kid of this.children) if (kid instanceof El) kid.all(test, out); return out; }
  byClass(name) { return this.all((el) => el.className.split(" ").includes(name)); }
}
const h = (tag, attrs, ...kids) => new El(tag, attrs, kids);
const row = (name, v, more) => Object.assign({name, v, status: "open", state: "quiet"}, more || {});
const E = {core: "hub", epoch: "e1", seq: 7, rows: [row("a", 1), row("b", 1)], serve: {refresh: 3, kb_found: null, space: null}};
const par = {postMessage() {}};
const from = (msg) => listeners.forEach((l) => l.fn({data: {harness: "store", msg}, origin: "http://board", source: par}));
// the real store.js and actions.js, framed (the lines come from the outer page), then the code of the test; `on`: the server sent core "hub"
globalThis.FACES = {personFace: () => h("span", {class: "fc fc-me"})};  // 1.9.2 (U7): the person is a face, not a word (live.js FACES)
globalThis.STATEV = {take: (r) => r}; globalThis.STALE = {age: () => 0, watch: () => {}};  // common.js (1.9.2, U8): the newest state seen, the stale mark: not under test here
function build(on, code) {
  const make = new Function("DATA", "SERVE", "window", "location", "setTimeout", "clearTimeout", "requestAnimationFrame", "addEventListener", "console", "h", "t", "TEXT", "par", "row",
    read("store.js") + "\n" + read("actions.js") + "\nSTORE.start(DATA);\n" + code);
  const api = make(on ? E : {serve: E.serve}, SERVE, {parent: par}, {origin: "http://board"}, (f) => ({f}), () => {}, (f) => frames.push(f), (type, fn) => listeners.push({type, fn}), console, h, (key) => (key === "board.colon" ? ": " : key), {"task.kind.dev": "Dev"}, par, row);
  if (on) from({t: "hello", epoch: "e1", seq: 7, snap: {rows: {a: row("a", 1), b: row("b", 1)}, order: ["a", "b"]}});
  return api;
}
"""

CHAT_FAKES = r"""
let closed = 0, asked = [], created = [];
const fields = {name: {value: " new-one "}, kind: {value: "dev"}, text: {value: "do the thing"}, thinking: {value: "high"}, source: {value: "src"}, links: {value: "ado:1"}, grill: {checked: true}};
const state = {busy: false, timer: 0, lang: "zh", domains: new Set(["kb1"]), skill: ""};
const {name, kind, text, thinking, source, links, grill} = fields;
const files = {list: () => [{name: "f.txt"}], refList: () => []};
const close = () => { closed++; };
const body = (step) => ({step, name: name.value.trim(), text: text.value});
const usedName = (raw) => String(raw || "").trim();  // chat.js: the name Create takes (W5-08: the place sends it, not the box as typed)
const tierOf = () => "";  // chat.js: the Quick (light) switch
const preset = null;  // chat.js create(preset): the form here is opened by hand, not from a Super card (H1: `preset.placed` tells that card)
const ask = (path, sent) => { asked.push([path, sent]); return Promise.resolve({pending: true}); };
const sync = () => {}, said = h("div"), view = {box: h("div"), inform() {}}, waiting = null;
const go = h("button");
const model = {value: ""}, sizes = {chosen: () => ""}, clearErrs = () => {}, harness = () => false, slider = {level: () => 0};  // (forms) the model and the window ride on the row too, so Retry keeps them
const display = {value: " Shown name "}, settingsBody = () => ({writes: ["walk-dev"], review: 1, workers: 1, credits: null, autorun: false}), linksOf = () => links.value, justMade = () => {}, draftCleared = () => {};  // 1.9.2 (N2, N3, F5): the display name, the panel's choices, the tickets, the Just made mark and the draft ride on the press too
"""

BOARD_FAKES = r"""
let partial = false;
let rows = [row("x", 1)], making = [], hidden = 0, asOf = "then", archiveTo = "", vscode = null, shown = "";
let openMenu = null, later = null, ringPop = null, renaming = null;
const drawn = [], created = [];
const draw = () => drawn.push({rows: rows.map((r) => r.name), making: making.map((m) => ({name: m.name, stage: m.stage, pending: Boolean(m.pending), error: m.error, cid: m.cid}))});
const paintStamp = () => {}, paintSpace = () => {}, paintFound = () => {}, paintElsewhere = () => {}, closeMenu = () => {};
const SHELL = {vs() {}}, CHAT = {seen() {}, create(preset) { created.push(preset); }}, superView = null, workbench = null, app = {};
const pollEvery = () => {};
const when = (x) => String(x), timeWords = (x) => String(x), timeSpan = (x) => String(x), spinner = () => h("i", {class: "spin"}), stepsNode = () => h("ol", {class: "stp"}), Status = {clock() {}};
"""


class PendingTests(unittest.TestCase):
    def run_js(self, setup: str, body: str) -> None:
        if not NODE:
            self.skipTest("node is not installed")
        chat, reply, live, lobby, board = source("chat.js"), source("reply.js"), source("live.js"), source("lobby.js"), source("board.js")
        pieces = {
            "go": between(chat, '    go.addEventListener("click", () => {\n      if (empty().length)', "    // 1.9.x, with the store on: the form closes"),  # 1.9.2 (U1): the press first checks the required model fields
            "place": between(chat, "    function place() {", "    // The options answer fills"),
            "send": between(reply, "  function send(queue) {", "  function open() {"),
            "sends": between(live, "  const sends = new Map(), sentOk = new Set();", "  // Takes an answer into the record."),
            "making": between(lobby, "function makingKind(item)", "Status.every("),
            "block": between(board, "  // 1.9.x views: begin", "  // 1.9.x views: end"),
            "tail": board[board.index("  function refresh(strict)"):board.rindex("})();")],
        }
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder) / "parts.json"
            data.write_text(json.dumps(pieces), encoding="utf-8")
            file = Path(folder) / "check.js"
            file.write_text(PRELUDE + "\n" + setup + "\n(async () => {\n" + body + "\n})().then(() => console.log('ok'), (e) => { console.error(e); process.exit(1); });\n", encoding="utf-8")
            done = subprocess.run([NODE, str(file), str(WEB), str(data)], capture_output=True, text=True, check=False)
        if done.returncode:  # the line of the test that failed, with the message
            import re
            found = re.search(r"check\.js:(\d+)", done.stderr)
            lines = (PRELUDE + "\n" + setup + "\n(async () => {\n" + body + "\n})()").split("\n")
            done.stderr = (lines[int(found.group(1)) - 1].strip()[:200] + "\n" if found else "") + done.stderr
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)
        self.assertIn("ok", done.stdout)

    # ---- New task ----
    SETUP = (
        "const CHAT_PREFIX = " + json.dumps("const empty = () => [], empties = () => {};  // 1.9.2 (U1): no required field is missing here\n" + CHAT_FAKES + BOARD_FAKES.replace("const drawn = [], created = [];", "const drawn = [];") + "\n") + ";\n"
        "const CHAT_SUFFIX = " + json.dumps("\nreturn {STORE, ACTIONS, press: () => { for (const fn of go.listeners.click) fn(); }, closedCount: () => closed, asked, created, drawn, getMaking: () => making, getRows: () => rows, follow, makingMarks, state, text, name};\n") + ";\n"
    )

    def new_task(self, on: bool, body: str) -> None:
        # the cut press handler registers itself on `go`; the board's tail is cut from its own mark and needs the store started first (build does that)
        self.run_js(self.SETUP + "\nconst page = (on) => build(on, [CHAT_PREFIX, parts.go, parts.place, parts.block, parts.tail, parts.making, CHAT_SUFFIX].join('\\n'));\nconst api = page(" + ("true" if on else "false") + ");\n", body)

    def test_off_the_form_posts_as_today_and_nothing_is_pending(self) -> None:
        self.new_task(False, r"""
api.press();
assert.strictEqual(api.closedCount(), 0);                       // the form stays open until the answer, as it did
assert.deepStrictEqual(api.asked.map((a) => a[0]), ["/api/create"]);
assert.strictEqual(api.asked[0][1].cid, undefined);             // no cid in the body
assert.strictEqual(api.asked[0][1].step, "act");
assert.deepStrictEqual(posts, []);                              // ACTIONS never ran
assert.deepStrictEqual(api.STORE.rows(), []);
await settle(); assert.strictEqual(api.closedCount(), 1); assert.strictEqual(SERVE.doneCalls, 1);   // the answer "handed over" closes it
""")

    def test_on_a_pending_row_is_in_what_list_and_lobby_draw_before_any_answer(self) -> None:
        self.new_task(True, r"""
await frame(); api.drawn.length = 0;
api.press();
assert.strictEqual(api.closedCount(), 1);                       // the form closes at the press
assert.deepStrictEqual(api.asked, []);                          // and does not ask by itself: ACTIONS.run posts
assert.strictEqual(posts.length, 1); assert.strictEqual(posts[0].path, "/api/create");
assert.ok(/^c-[0-9a-f]{16}$/.test(posts[0].body.cid)); assert.strictEqual(posts[0].body.step, "act"); assert.deepStrictEqual(posts[0].body.attachments, [{name: "f.txt"}]);
const item = api.STORE.read().shadows[0];           // in the store the same instant
assert.strictEqual(item.act, "create"); assert.strictEqual(item.name, "new-one"); assert.strictEqual(item.kind, "dev"); assert.strictEqual(item.state, "sending");
assert.strictEqual(item.form.text, "do the thing"); assert.strictEqual(item.form.grill, true); assert.strictEqual(item.form.lang, "zh");
await frame();                                                  // one frame later: List and Lobby (both read `making`) hold it, as a "Being created" entry, before any answer
assert.strictEqual(api.drawn.length, 1);
assert.deepStrictEqual(api.drawn[0].making, [{name: "new-one", stage: "asking", pending: true, error: "", cid: item.cid}]);
assert.deepStrictEqual(api.drawn[0].rows, ["a", "b"]);          // not a row of the tasks
""")

    def test_it_goes_in_the_same_frame_the_making_entry_or_the_row_with_its_cid_arrives(self) -> None:
        self.new_task(True, r"""
api.press(); await frame();
const cid = posts[0].body.cid; api.drawn.length = 0;
posts[0].ok({result: {pending: true}}); await frame();         // the ok answer alone changes nothing: still pending, not confirmed
assert.strictEqual(api.getMaking().length, 1); assert.strictEqual(api.getMaking()[0].pending, true);
from({t: "ev", seq: 8, topic: "rows", making: [{name: "new-one", kind: "dev", stage: "asking", stage_since: "2026-11-26T10:00:00Z", cid}]});
await frame();                                                  // the server's entry: one draw, the entry of the server and no pending one
assert.deepStrictEqual(api.drawn.map((d) => d.making.map((m) => [m.name, m.pending])), [[["new-one", false]]]);
from({t: "ev", seq: 9, topic: "rows", put: {"new-one": row("new-one", 1, {cid})}, making: []});
await frame();                                                  // the row: one draw, a row and no entry, and nothing pending is left in the store
assert.deepStrictEqual(api.drawn.slice(-1)[0], {rows: ["a", "b", "new-one"], making: []});
assert.strictEqual(api.drawn.length, 2);
assert.ok(!api.STORE.read().shadows.length);
// the row may come with no making entry in between
api.name.value = " second "; api.press(); await frame(); const cid2 = posts[1].body.cid;
assert.strictEqual(api.getMaking().length, 1);
from({t: "ev", seq: 10, topic: "rows", put: {"second": row("second", 2, {cid: cid2})}});
await frame();
assert.strictEqual(api.getMaking().length, 0); assert.ok(!api.STORE.read().shadows.length);
""")

    def test_a_failed_answer_gives_the_failed_look_with_the_reason_retry_and_remove_and_keeps_the_typed_words(self) -> None:
        self.new_task(True, r"""
api.press(); await frame(); api.drawn.length = 0;
posts[0].no("A task of this name exists", {}); await settle(); await frame();
const made = api.getMaking()[0];
assert.deepStrictEqual([made.stage, made.error, made.pending], ["refused", "A task of this name exists", true]);   // the board's failed look of a created task, with the server's reason
const marks = api.makingMarks(made, false);
assert.ok(marks.textContent.includes("waits.stage.notmade") && marks.textContent.includes("A task of this name exists"));
assert.strictEqual(marks.byClass("spin").length, 0);            // no spinner: it is not being made
const retry = marks.byClass("mk-retry")[0], remove = marks.byClass("mk-x")[0];
assert.ok(retry && remove);
assert.ok(marks.textContent.indexOf("A task of this name exists") < marks.textContent.indexOf("waits.pending.retry"));   // the reason, then Retry and the x: a x in front of the reason read as its icon
retry.click();                                                  // Retry: the row goes and the form opens again with what was typed
assert.ok(!api.STORE.read().shadows.length);
assert.strictEqual(api.created.length, 1);
assert.deepStrictEqual([api.created[0].name, api.created[0].text, api.created[0].kind, api.created[0].links, api.created[0].grill, api.created[0].lang, api.created[0].failed], ["new-one", "do the thing", "dev", "ado:1", true, "zh", "A task of this name exists"]);
assert.strictEqual(api.created[0].note, undefined);              // not a plain remark: the form says it as an error
assert.deepStrictEqual(api.created[0].domains, ["kb1"]);
// Remove: nothing was made, so only the row goes and no /api/making call is made
api.press(); await frame(); posts[1].no("host said no", {}); await settle(); await frame();
const again = api.makingMarks(api.getMaking()[0], true);        // the Lobby's short form has them too
assert.ok(again.byClass("mk-retry").length === 1);
const before = posts.length; again.byClass("mk-x")[0].click(); await frame();
assert.strictEqual(posts.length, before); assert.deepStrictEqual(api.getMaking(), []);
// a row the server's own refusal made keeps its old look: no Retry, the dismiss call
const server = {name: "old", kind: "dev", stage: "refused", error: "no", stage_since: "x", since: "x"};
const old = api.makingMarks(server, false); assert.strictEqual(old.byClass("mk-retry").length, 0);
old.byClass("mk-x")[0].click(); assert.strictEqual(posts[posts.length - 1].path, "/api/making");
""")

    # ---- a message ----
    SEND = (
        "const SEND_PREFIX = " + json.dumps(r"""
const box = {value: ""}, mine = {busy: false, lang: "en", quote: null}, info = {name: "t1"};
const mode = () => ({kind: "send"}), quoted = (x) => x, said = h("div"), later = null;
const files = {reading: () => false, list: () => [{name: "f.txt"}], clear() { cleared.push(1); }};
const cleared = [], sent = [];
const sync = () => {}, shut = () => {}, paintQuote = () => {}, copyFallback = (x) => h("pre", null, x);
const LIVE = {sent: (uid) => sent.push(uid)};
""") + ";\n"
        "const SEND_SUFFIX = " + json.dumps("\nreturn {STORE, ACTIONS, box, mine, send, retry, cleared, sent, said};\n") + ";\n"
    )

    def message(self, on: bool, body: str) -> None:
        self.run_js(self.SEND + "\nconst api = build(" + ("true" if on else "false") + ", SEND_PREFIX + parts.send + SEND_SUFFIX);\n", body)

    def test_off_the_reply_box_posts_as_today(self) -> None:
        self.message(False, r"""
api.box.value = "hello";
api.send(false);
assert.strictEqual(api.box.value, "hello");                     // cleared only when the answer is ok
assert.strictEqual(posts.length, 1); assert.strictEqual(posts[0].path, "/api/send");
assert.strictEqual(posts[0].body.cid, undefined); assert.strictEqual(posts[0].body.body, "hello");
posts[0].ok({result: {}}); await settle();
assert.strictEqual(api.box.value, ""); assert.strictEqual(SERVE.doneCalls, 1);
assert.deepStrictEqual(api.sent, []); assert.deepStrictEqual(api.STORE.rows(), []);
""")

    def test_on_the_box_clears_at_the_press_and_the_message_is_pending_with_what_was_typed(self) -> None:
        self.message(True, r"""
api.box.value = "  hello there "; api.send(false);
assert.strictEqual(api.box.value, ""); assert.strictEqual(api.cleared.length, 1);   // cleared at once
assert.strictEqual(posts.length, 1); assert.ok(/^c-[0-9a-f]{16}$/.test(posts[0].body.cid)); assert.strictEqual(posts[0].body.body, "hello there");
const item = api.STORE.read().shadows[0];
assert.deepStrictEqual([item.act, item.task, item.text, item.state], ["send", "t1", "hello there", "sending"]);
assert.ok(item.uid); assert.strictEqual(item.name, undefined);   // no name: it is no row of a task
posts[0].ok({result: {}}); await settle();
assert.deepStrictEqual(api.sent, [item.uid]);                   // Live is told: the small line goes, the bubble waits for the real message
assert.strictEqual(api.STORE.read().shadows[0].state, "sending");   // the store does not say "sent" either: the real message does
""")

    def test_on_a_failed_send_keeps_the_item_with_its_reason_puts_the_text_back_and_retry_sends_the_same_call(self) -> None:
        self.message(True, r"""
api.box.value = "hello"; api.send(false);
posts[0].no("The chat is busy", {}); await settle();
const item = api.STORE.read().shadows[0];
assert.deepStrictEqual([item.state, item.why], ["failed", "The chat is busy"]);
assert.strictEqual(api.box.value, "hello");                     // back in the box: it was empty
assert.deepStrictEqual(api.sent, []);
// a box that has new words in it by then is not overwritten
api.box.value = "other"; api.send(false); api.box.value = "new words"; posts[1].no("x", {}); await settle();
assert.strictEqual(api.box.value, "new words");
// Retry: the item is replaced by a new pending item with the same call
const failed = api.STORE.read().shadows.filter((r) => r.state === "failed")[0];
const count = api.STORE.read().shadows.length, sentBefore = posts.length;
api.box.value = ""; api.retry(failed);
assert.strictEqual(posts.length, sentBefore + 1); assert.deepStrictEqual(posts[posts.length - 1].body.body, failed.call.body.body);
assert.ok(!api.STORE.read().shadows.some((r) => r.cid === failed.cid));
assert.strictEqual(api.STORE.read().shadows.length, count);
assert.strictEqual(api.STORE.read().shadows.slice().pop().state, "sending");
""")

    def test_steer_is_a_mark_not_a_bubble_and_waits_for_the_server_word(self) -> None:
        self.message(True, r"""
api.box.value = "hello";
const steer = new Function("box", "mine", "info", "mode", "quoted", "said", "files", "sync", "shut", "paintQuote", "copyFallback", "LIVE", "SERVE", "STORE", "ACTIONS", "h", "t", "cleared",
  parts.send + "\nreturn send;");
const send = steer(api.box, api.mine, {name: "t1"}, () => ({kind: "steer"}), (x) => x, h("div"), {reading: () => false, list: () => [], clear() {}}, () => {}, () => {}, () => {}, () => h("pre"), {sent() {}}, SERVE, api.STORE, api.ACTIONS, h, (k) => k, []);
send(false);
assert.strictEqual(posts.length, 1); assert.strictEqual(posts[0].path, "/api/steer"); assert.ok(/^c-[0-9a-f]{16}$/.test(posts[0].body.cid));   // 1.9.x delivery 3a: the call has a cid ...
assert.strictEqual(api.STORE.read().shadows.length, 0);                                    // ... and is no bubble in Live and no row: a mark (the reply panel's own button says "working")
assert.strictEqual(api.STORE.marks("t1", "steer").length, 1); assert.strictEqual(api.STORE.marks("t1", "steer")[0].state, "sending");
assert.strictEqual(api.box.value, "hello");                                                                 // the words stay in the box until the server says it took them
""")

    # ---- the bubble in Live ----
    LIVE_SETUP = (
        "const LIVE_PREFIX = " + json.dumps(r"""
const st = {task: "tasks/t1", full: new Map()}, feed = h("ul");
const retried = [], REPLY = {retry(item) { retried.push(item.cid); }};
""") + ";\n"
        "const LIVE_SUFFIX = " + json.dumps("\nreturn {STORE, ACTIONS, st, feed, paintSends, sentOk, retried};\n") + ";\n"
    )

    def bubble(self, body: str) -> None:
        self.run_js(self.LIVE_SETUP + "\nconst api = build(true, LIVE_PREFIX + parts.sends + LIVE_SUFFIX);\nconst send = (text, uid) => { api.ACTIONS.run({path: '/api/send', body: {}, pending: {act: 'send', task: 't1', text, uid}}).catch(() => {}); return posts[posts.length - 1]; };\n", body)

    def test_the_bubble_shows_at_once_with_sending_and_goes_when_the_real_message_comes(self) -> None:
        self.bubble(r"""
const first = send("hello", "u1");
api.paintSends(false);                                          // the store's own frame calls this: the bubble is in the feed at once
assert.strictEqual(api.feed.children.length, 1);
const li = api.feed.children[0];
assert.ok(li.className.includes("fi-me") && li.className.includes("fi-pending"));   // the same line as the person's steering message
assert.strictEqual(li.byClass("me-tx")[0].textContent, "hello");
assert.strictEqual(li.byClass("me-pend")[0].textContent, "desk.live.pending.sending");
api.STORE.pend({cid: "c-x", act: "send", task: "elsewhere", text: "not here", uid: "u8"}); api.paintSends(false);
assert.strictEqual(api.feed.children.length, 1);                // a message to another task is not drawn here
// the real message arrives while the answer has not: the bubble stays (a message that was not confirmed is not replaced)
api.st.full.set("m1", {k: "me", id: "m1"}); api.paintSends(true);
assert.strictEqual(api.feed.children.length, 1);
first.ok({result: {}}); await settle();
api.sentOk.add("u1"); api.paintSends(false);                    // Live.sent(uid): the small line goes and, the real message being there already, so does the bubble
assert.ok(!api.feed.children.includes(li));
""")

    def test_an_ok_answer_takes_the_line_away_and_the_real_message_replaces_the_bubble_never_both(self) -> None:
        self.bubble(r"""
send("hello", "u1"); api.paintSends(false);
const li = api.feed.children[0];
api.sentOk.add("u1"); api.paintSends(false);                    // ok: no "Sending…" line, the bubble is still the person's message
assert.strictEqual(li.byClass("me-pend")[0].hidden, true);
assert.ok(api.feed.children.includes(li));
api.st.full.set("m1", {k: "me", id: "m1"});
api.paintSends(true);                                           // the call that draws the real message takes the bubble away: one line, not two
assert.strictEqual(api.feed.children.length, 0);
assert.ok(!api.STORE.read().shadows.length);
// two messages: the first real one takes the first bubble only
send("one", "u2"); send("two", "u3"); api.paintSends(false); api.sentOk.add("u2"); api.sentOk.add("u3"); api.paintSends(false);
api.st.full.set("m2", {k: "me", id: "m2"}); api.paintSends(true);
assert.strictEqual(api.feed.children.length, 1); assert.strictEqual(api.feed.children[0].byClass("me-tx")[0].textContent, "two");
""")

    def test_a_send_that_did_not_apply_says_so_and_keeps_its_words(self) -> None:
        self.bubble(r"""
send("hello", "u1"); api.paintSends(false);
const item = api.STORE.read().of("t1").find((one) => one.act === "send");
api.STORE.notApplied(item.cid, "The task is closed."); api.paintSends(false);
const li = api.feed.children[0], line = li.byClass("me-pend")[0];
assert.ok(line.textContent.startsWith("waits.intent.notapplied"));   // not "Not sent": the server did not apply it because the state had changed
assert.strictEqual(li.byClass("me-tx")[0].textContent, "hello");     // the words stay
assert.strictEqual(line.all((el) => el.tag === "button").length, 2); // Retry and Remove
""")

    def test_a_failed_bubble_is_red_with_the_reason_retry_and_remove(self) -> None:
        self.bubble(r"""
const call = send("hello", "u1"); api.paintSends(false);
call.no("The chat is closed", {}); await settle();
api.paintSends(false);
const li = api.feed.children[0], line = li.byClass("me-pend")[0];
assert.ok(line.className.split(" ").includes("bad"));           // the red look
assert.ok(line.textContent.startsWith("desk.live.pending.failed: The chat is closed"));
assert.strictEqual(li.byClass("me-tx")[0].textContent, "hello");   // the words stay
const [retry, remove] = line.all((el) => el.tag === "button");
assert.ok(retry && remove);
retry.click(); assert.strictEqual(api.retried.length, 1);
remove.click(); api.paintSends(false);
assert.strictEqual(api.feed.children.length, 0); assert.ok(!api.STORE.read().shadows.length);
// a failed one is never taken for a confirmed one, even when Live was told "ok" and a message comes
send("again", "u2"); api.paintSends(false); const second = posts[posts.length - 1]; second.no("no", {}); await settle();
api.sentOk.add("u2"); api.st.full.set("m3", {k: "me", id: "m3"}); api.paintSends(true);
assert.strictEqual(api.feed.children.length, 1);
""")

    def test_the_source_wires_the_pieces(self) -> None:
        live, reply, chat, board = source("live.js"), source("reply.js"), source("chat.js"), source("board.js")
        self.assertIn("sent(uid) { sentOk.add(uid); paintSends(false); },", live)
        self.assertIn("STORE.watch(() => { if (STORE.on()) paintSends(false); });", live)
        self.assertIn("    paintSends(true);\n", live)
        self.assertIn("    retry,\n", reply)
        self.assertIn('if (typeof STORE !== "undefined" && STORE.on() && typeof ACTIONS !== "undefined") { place(); return; }', chat)
        self.assertIn("item.act === \"create\"", source("store.js"))  # a pending New task is drawn through the `making` list: the store (the one reader, step 51) adds it
        self.assertIn("seen_.making()", board)
        self.assertIn('t("waits.pending.failed.form", {error: filled.failed})', chat)  # Retry: the reason, as an error (forms: beside Create, or under the field it is about)
        self.assertIn("if (filled.failed) { const key = fieldOf(filled.failed, {name: filled.name}); if (key) showErr(key, filled.failed);", chat)
        for name in ("waits.stage.notmade", "waits.pending.retry", "waits.pending.remove", "waits.pending.retry.tip", "waits.pending.remove.tip", "waits.pending.failed.form", "desk.live.pending.sending", "desk.live.pending.failed", "desk.live.pending.retry", "desk.live.pending.remove"):
            for language in ("en", "zh"):
                table = json.loads((WEB.parents[2] / "core" / f"messages.{language}.json").read_text(encoding="utf-8"))
                self.assertIn(name, table, (name, language))
                self.assertTrue(table[name].strip())
            self.assertTrue(name.startswith(("waits.", "desk.")))  # the prefixes a page's text table carries


if __name__ == "__main__":
    unittest.main()
