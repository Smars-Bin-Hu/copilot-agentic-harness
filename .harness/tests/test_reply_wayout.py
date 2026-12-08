"""1.9.14: a chat that cannot take a message and has nothing to answer on the page is not a dead end (reply.js `mode`, `stuck`; desk.js `quiet`).
The chat of a task says `input` (it waits for a person) while the board holds no question or call of it: the session went on with another task, or the host's list is old. Send was off with
"Answer that first" and nothing to answer. The panel now says so after a few seconds and offers a new chat; the card of a task no session holds makes the new chat itself.
reply.js runs in node with a small fake page."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import support  # noqa: F401 - puts the engine on the path

ENGINE = Path(__file__).resolve().parents[1] / "engine"
WEB = ENGINE / "modules" / "task" / "web"
NODE = shutil.which("node")

PRELUDE = r"""
const fs = require("fs"), assert = require("assert");
class Node_ {
  constructor(tag, text) { this.tag = tag; this.text = text; this.children = []; this.parent = null; this.attrs = {}; this.listeners = {}; this.set = new Set(); this.value = ""; this.disabled = false; this.dataset = {}; this.hidden = false; this.title = ""; this.style = {}; this.open = false; }
  get classList() { const s = this.set; return {add: (c) => s.add(c), remove: (c) => s.delete(c), contains: (c) => s.has(c), toggle: (c, on) => ((on === undefined ? !s.has(c) : on) ? s.add(c) : s.delete(c))}; }
  get textContent() { return this.text !== undefined ? this.text : this.children.map((c) => c.textContent).join(""); }
  set textContent(v) { this.text = undefined; this.children = [new Node_("#text", String(v))]; }
  get firstChild() { return this.children[0] || null; }
  setAttribute(k, v) { this.attrs[k] = v; if (k === "class") String(v).split(" ").filter(Boolean).forEach((c) => this.set.add(c)); if (k === "hidden") this.hidden = true; if (k === "title") this.title = v; if (k.startsWith("data-")) this.dataset[k.slice(5)] = v; }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  removeAttribute(k) { delete this.attrs[k]; }
  append(...kids) { for (const k of kids) { if (k.parent) k.parent.children.splice(k.parent.children.indexOf(k), 1); k.parent = this; this.children.push(k); } }
  replaceChildren(...kids) { for (const c of this.children) c.parent = null; this.children = []; this.append(...kids); }
  remove() { if (this.parent) this.parent.children.splice(this.parent.children.indexOf(this), 1); this.parent = null; }
  addEventListener(n, f) { (this.listeners[n] = this.listeners[n] || []).push(f); }
  removeEventListener() {}
  fire(n, e) { for (const f of this.listeners[n] || []) f(e || {target: this, preventDefault() {}}); }
  focus() {} blur() {} setSelectionRange() {} scrollIntoView() {}
  getBoundingClientRect() { return {left: 0, top: 0, right: 400, bottom: 300, width: 400, height: 300}; }
  contains(o) { while (o) { if (o === this) return true; o = o.parent; } return false; }
  closest() { return null; }
  all(pred, out = []) { for (const c of this.children) { if (pred(c)) out.push(c); c.all(pred, out); } return out; }
  querySelectorAll() { return []; }
  querySelector() { return null; }
}
const BODY = new Node_("body"), ROOT = new Node_("html");
const document = {body: BODY, documentElement: ROOT, activeElement: null, addEventListener() {}, removeEventListener() {}, querySelector: () => null, createElementNS: (ns, tag) => new Node_(tag)};
function h(tag, attrs, ...kids) {
  const n = new Node_(tag);
  for (const [k, v] of Object.entries(attrs || {})) { if (v === null || v === undefined || v === false) continue; n.setAttribute(k, v); }
  for (const c of kids.flat(Infinity)) { if (c === null || c === undefined || c === false) continue; n.append(c instanceof Node_ ? c : new Node_("#text", String(c))); }
  return n;
}
let now = 1000000; const timers = [];
const RealDate = Date;
class Date_ extends RealDate { static now() { return now; } }
const setTimeout_ = (f, ms) => { const one = {f, at: now + (ms || 0), on: true}; timers.push(one); return one; };
const clearTimeout_ = (one) => { if (one) one.on = false; };
const advance = (ms) => { const end = now + ms; for (;;) { const next = timers.filter((one) => one.on && one.at <= end).sort((a, b) => a.at - b.at)[0]; if (!next) break; now = next.at; next.on = false; next.f(); } now = end; };
const store = {getItem: () => null, setItem() {}, removeItem() {}};
let live = null;  // what LIVE.data() says: null, or {bound, state, items}
const went = [];  // the tasks a new chat was asked for
const LIVE = {data: () => live, want() {}, onChange() {}, sent() {}};
const SERVE = {post: () => Promise.resolve({result: {text: ""}}), done() {}, failed() {}, reasons: () => [], open: () => false, runs: () => true};
const CHAT = {fileTray: () => ({tray: new Node_("div"), attach: new Node_("button"), picker: new Node_("input"), reading: () => false, list: () => [], clear() {}, zone() {}, reset() {}, count: () => 0, take: () => [], put() {}, paste() {}, add() {}}), stop() {}, withdraw() {}};
const code = fs.readFileSync(process.argv[2], "utf8");
const make = new Function("document", "window", "navigator", "localStorage", "sessionStorage", "Element", "h", "t", "setTimeout", "clearTimeout", "Date", "LIVE", "SERVE", "CHAT", "chatGoOn", "copyCommand", "requestAnimationFrame", "addEventListener", "innerWidth", "innerHeight", "getComputedStyle",
  code + "\nreturn REPLY;");
const REPLY = make(document, {addEventListener() {}, matchMedia: () => ({matches: false, addEventListener() {}}), innerWidth: 1200, innerHeight: 800}, {platform: "Mac"}, store, store, Node_, h, (key) => key, setTimeout_, clearTimeout_, Date_, LIVE, SERVE, CHAT,
  (name) => went.push(name), () => {}, (f) => f(), () => {}, 1200, 800, () => ({}));
const find = (pred) => BODY.all(pred)[0];
const hint = () => find((n) => n.set.has("rp-hint")).textContent;
const fresh = () => find((n) => n.tag === "button" && n.textContent === "desk.newchat.go");
const send = () => find((n) => n.tag === "button" && n.textContent === "desk.reply.send");
const box = () => find((n) => n.tag === "textarea" && n.set.has("rp-text"));
const say = (state, more) => REPLY.update(Object.assign({name: "task-a", show: true, starting: false, reply: "en", state, ask: "", asked: false, count: 0}, more || {}));
"""


class ReplyWayOutTests(unittest.TestCase):
    def run_js(self, body: str) -> None:
        if not NODE:
            self.skipTest("node is not installed")
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "check.js"
            file.write_text(PRELUDE + "\n(async () => {\n" + body + "\n})().then(() => console.log('ok'), (e) => { console.error(e); process.exit(1); });\n", encoding="utf-8")
            done = subprocess.run([NODE, str(file), str(WEB / "reply.js")], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)
        self.assertIn("ok", done.stdout)

    def test_a_chat_that_waits_with_nothing_to_answer_offers_a_new_chat(self) -> None:
        self.run_js(r"""
say("input"); REPLY.open(); box().value = "go on";
say("input");
assert.strictEqual(hint(), "desk.reply.input");      // the page's data may be a second behind: not at once
assert.strictEqual(fresh().hidden, true);
assert.strictEqual(send().disabled, true);
advance(4100);                                        // the panel's own clock draws it again: no poll is needed
assert.strictEqual(hint(), "desk.reply.stuck");
assert.strictEqual(fresh().hidden, false);
assert.strictEqual(send().disabled, true);           // Send stays off: the chat cannot take the words
fresh().fire("click");
assert.deepStrictEqual(went, ["task-a"]);            // the dialog of a new chat for this task
assert.strictEqual(REPLY.isOpen(), false);
assert.strictEqual(box().value, "go on");            // what was typed stays in the box
""")

    def test_a_chat_that_waits_for_something_the_page_shows_keeps_answer_that_first(self) -> None:
        self.run_js(r"""
say("input", {asked: true}); REPLY.open(); advance(10000); say("input", {asked: true});
assert.strictEqual(hint(), "desk.reply.input");
assert.strictEqual(fresh().hidden, true);
say("input", {asked: true, ask: "question"}); box().value = "words"; say("input", {asked: true, ask: "question"});
assert.strictEqual(hint(), "desk.reply.say");        // a question: the words skip it
assert.strictEqual(send().disabled, false);
assert.strictEqual(fresh().hidden, true);
""")

    def test_the_answer_that_comes_in_time_stops_the_clock(self) -> None:
        self.run_js(r"""
say("input"); REPLY.open(); advance(2000);
say("input", {asked: true}); advance(5000); say("input", {asked: true});   // the card of the call came with the next poll
assert.strictEqual(hint(), "desk.reply.input");
assert.strictEqual(fresh().hidden, true);
say("input"); say("input");                                                 // it went away again: the clock starts anew
assert.strictEqual(fresh().hidden, true);
advance(4100);
assert.strictEqual(fresh().hidden, false);
""")

    def test_an_error_or_an_unknown_state_offers_it_at_once_and_a_chat_that_works_does_not(self) -> None:
        self.run_js(r"""
REPLY.open();
for (const state of ["error", "unknown"]) { say(state); assert.strictEqual(fresh().hidden, false, state); assert.strictEqual(hint(), "desk.reply.state", state); }
for (const state of ["idle", "busy"]) { say(state); assert.strictEqual(fresh().hidden, true, state); }
say("error", {starting: true}); assert.strictEqual(fresh().hidden, true);  // the board already makes a chat: no second one
ROOT.classList.add("vs-down"); say("error"); assert.strictEqual(fresh().hidden, true);  // the link is down: no chat can be made
assert.strictEqual(hint(), "desk.reply.off");
""")

    def test_the_live_state_of_the_chat_counts_before_the_page_s(self) -> None:
        self.run_js(r"""
live = {bound: true, state: "input", items: []};
say("idle"); REPLY.open(); say("idle"); advance(4100);
assert.strictEqual(hint(), "desk.reply.stuck");
assert.strictEqual(fresh().hidden, false);
""")


class UnheldCardTests(unittest.TestCase):
    def test_the_card_of_a_task_no_session_holds_makes_the_new_chat(self) -> None:
        desk = (WEB / "desk.js").read_text(encoding="utf-8")
        self.assertIn('const go = served() && typeof goOnButton === "function";', desk)
        self.assertIn('hint: t(go ? "desk.actions.unheld.go" : "desk.actions.unheld.hint"), prompt: go ? "" : t("desk.unheld.prompt", {name: desk.name}), newchat: go};', desk)  # a saved copy keeps the words to say
        self.assertIn('resumeButton(), idle.newchat ? goOnButton(desk.name, "big") : null, idle.prompt ? promptLine(idle.prompt) : null, jump]', desk)
        self.assertIn('asked: Boolean(desk.ask), count:', desk)  # the panel knows whether the page shows what the chat waits for

    def test_the_words_are_there_in_both_languages(self) -> None:
        for lang in ("en", "zh"):
            words = json.loads((ENGINE / "core" / f"messages.{lang}.json").read_text(encoding="utf-8"))
            for key in ("desk.reply.stuck", "desk.actions.unheld.go"):
                self.assertTrue(words.get(key), f"{lang}: {key}")
        en = json.loads((ENGINE / "core" / "messages.en.json").read_text(encoding="utf-8"))
        self.assertNotIn("ask for the task by name", en["desk.actions.unheld.go"])  # the served card no longer sends the person to a chat by hand


if __name__ == "__main__":
    unittest.main()
