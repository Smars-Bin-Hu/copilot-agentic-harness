"""A slow approval must not block the page (serve.js `act`, `settle`, the registry `running`; common.js `actionButton`).
serve.js runs in node with a small fake page: the buttons, the window and the clock are fakes, the server answers when the test says so."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import support  # noqa: F401 - puts the engine on the path

WEB = Path(__file__).resolve().parents[1] / "engine" / "modules" / "task" / "web"
NODE = shutil.which("node")

PRELUDE = r"""
const fs = require("fs"), assert = require("assert");
class Node_ {
  constructor(tag, text) { this.tag = tag; this.text = text; this.children = []; this.parent = null; this.attrs = {}; this.listeners = {}; this.set = new Set(); this.value = ""; this.checked = false; this.disabled = false; this.dataset = {}; this.hidden = false; }
  get classList() { const s = this.set; return {add: (c) => s.add(c), remove: (c) => s.delete(c), contains: (c) => s.has(c), toggle: (c) => (s.has(c) ? s.delete(c) : s.add(c))}; }
  get isConnected() { let n = this; while (n) { if (n === BODY) return true; n = n.parent; } return false; }
  get offsetParent() { return this.isConnected ? BODY : null; }
  get textContent() { return this.text !== undefined ? this.text : this.children.map((c) => c.textContent).join(""); }
  set textContent(v) { this.text = undefined; this.children = [{textContent: String(v), parent: this}]; }
  setAttribute(k, v) { this.attrs[k] = v; if (k === "data-label") this.dataset.label = v; if (k === "class") String(v).split(" ").filter(Boolean).forEach((c) => this.set.add(c)); if (k === "value") this.value = v; if (k === "type") this.type = v; }
  removeAttribute(k) { delete this.attrs[k]; }
  append(...kids) { for (const k of kids) { if (k.parent) k.parent.children.splice(k.parent.children.indexOf(k), 1); k.parent = this; this.children.push(k); } }
  replaceChildren(...kids) { this.children = []; this.append(...kids); }
  remove() { if (this.parent) this.parent.children.splice(this.parent.children.indexOf(this), 1); this.parent = null; }
  addEventListener(n, f) { (this.listeners[n] = this.listeners[n] || []).push(f); }
  removeEventListener() {}
  fire(n, e) { for (const f of this.listeners[n] || []) f(e || {}); }
  focus() {}
  get lastChild() { return this.children[this.children.length - 1] || null; }
  contains(o) { while (o) { if (o === this) return true; o = o.parent; } return false; }
  all(pred, out = []) { for (const c of this.children) { if (c instanceof Node_) { if (pred(c)) out.push(c); c.all(pred, out); } } return out; }
  querySelectorAll(sel) { const tags = sel.split(",").map((s) => s.trim().match(/^[a-z]+/)[0]); const noBox = sel.includes(":not([type=checkbox])"); return this.all((n) => tags.includes(n.tag) && !(noBox && n.type === "checkbox")); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}
const BODY = new Node_("body");
const document = {body: BODY, activeElement: null, addEventListener() {}, removeEventListener() {}, querySelector: () => null};
function h(tag, attrs, ...kids) {
  const n = new Node_(tag);
  for (const [k, v] of Object.entries(attrs || {})) { if (v === null || v === undefined || v === false) continue; n.setAttribute(k, v); }
  for (const c of kids.flat(Infinity)) { if (c === null || c === undefined || c === false) continue; n.append(c instanceof Node_ ? c : new Node_("#text", String(c))); }
  return n;
}
let now = 0; const timers = [];
const setTimeout_ = (f, ms) => { const t = {f, at: now + ms, on: true}; timers.push(t); return t; };
const clearTimeout_ = (t) => { if (t) t.on = false; };
const advance = (ms) => { const end = now + ms; for (;;) { const next = timers.filter((t) => t.on && t.at <= end).sort((a, b) => a.at - b.at)[0]; if (!next) break; now = next.at; next.on = false; next.f(); } now = end; };
const flush = async () => { for (let i = 0; i < 20; i++) await Promise.resolve(); };
const calls = [], markedNow = new Set();  // the marks the page's calls were given; the (task|act) pairs the store would say are on their way
const acts = [];  // the pending POSTs to /api/act: {body, ok(data), no(message)}
const fetch_ = (path, opts) => {
  const body = JSON.parse(opts.body || "{}");
  if (path !== "/api/act") return Promise.resolve({ok: true, json: () => Promise.resolve({paired: true, started: "", now: ""})});
  return new Promise((resolve) => acts.push({body, ok: (data) => resolve({ok: true, json: () => Promise.resolve(data)}), no: (message) => resolve({ok: false, status: 409, json: () => Promise.resolve({error: message})})}));
};
const code = fs.readFileSync(process.argv[2], "utf8");
const make = new Function("DATA", "document", "window", "location", "history", "fetch", "Node", "h", "t", "plainWords", "isEnter", "copyCommand", "requestAnimationFrame", "setTimeout", "clearTimeout", "CHAT", "AUTORUN", "DOCK", "TERM", "ACTIONS",
  code + "\nreturn SERVE;");
const SERVE = make({serve: {actions: ["approve-plan", "confirm-req", "accept"]}}, document, {addEventListener() {}}, {hash: "", pathname: "/", reload() {}}, {replaceState() {}}, fetch_, Node_, h, (k) => k, (s) => String(s), () => false, () => {}, (f) => f(), setTimeout_, clearTimeout_, {}, {}, {}, {}, {call: (path, body, mark) => { calls.push(mark); return SERVE.post(path, body); }, placed: (promise) => promise, holdable: () => false, marked: (task, act) => markedNow.has(task + "|" + act)});  // ACTIONS: the store is off here, so a marked call is the plain post
let refreshed = 0; SERVE.onChange(() => { refreshed++; });
const row = {name: "task-one"}, item = {action: "approve-plan"};
const button = () => h("button", {class: "act", "data-label": "Approve plan"}, "Approve plan");
const windows = () => BODY.children.filter((c) => c.set && c.set.has("shade"));
const field = () => windows()[0].all((n) => n.tag === "input" && n.set.has("code"))[0];
const press = (label) => windows()[0].all((n) => n.tag === "button" && n.textContent === label)[0];
const PREVIEW = {result: {screen: ["the plan"], ask: "type ABC"}};
async function open(btn) {  // press the button, answer the preview, the window is there
  SERVE.act(btn, row, item); await flush();
  const p = acts.shift(); assert.strictEqual(p.body.step, "preview"); p.ok(PREVIEW); await flush();
}
"""


class ActBehindTests(unittest.TestCase):
    def run_js(self, body: str) -> None:
        if not NODE:
            self.skipTest("node is not installed")
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "check.js"
            file.write_text(PRELUDE + "\n(async () => {\n" + body + "\n})().then(() => console.log('ok'), (e) => { console.error(e); process.exit(1); });\n", encoding="utf-8")
            done = subprocess.run([NODE, str(file), str(WEB / "serve.js")], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)
        self.assertIn("ok", done.stdout)

    def test_the_preview_waits_on_its_button_and_never_holds_the_page(self) -> None:
        self.run_js(r"""
const b = button(); BODY.append(b);
SERVE.act(b, row, item); await flush();
assert.strictEqual(b.disabled, true); assert.strictEqual(b.textContent, "board.serve.working");
assert.strictEqual(SERVE.busy(), false);          // the page keeps refreshing
assert.strictEqual(SERVE.running("task-one", "approve-plan"), true);
assert.strictEqual(SERVE.running("task-two", "approve-plan"), false);
const again = button(); BODY.append(again); SERVE.act(again, row, item); await flush();
assert.strictEqual(acts.length, 1);               // a second press of the same task+action does nothing
// the page draws the button again: the new node says "working" too
const redrawn = button(); BODY.append(redrawn); assert.strictEqual(SERVE.running("task-one", "approve-plan", redrawn), true);
assert.strictEqual(redrawn.disabled, true); assert.strictEqual(redrawn.textContent, "board.serve.working");
acts.shift().ok(PREVIEW); await flush();
assert.strictEqual(windows().length, 1); assert.strictEqual(SERVE.running("task-one", "approve-plan"), false);
assert.strictEqual(b.disabled, false); assert.strictEqual(b.textContent, "Approve plan"); assert.strictEqual(redrawn.textContent, "Approve plan");
""")

    def test_a_slow_act_closes_the_window_after_700_ms_and_goes_on_behind_the_page(self) -> None:
        self.run_js(r"""
const b = button(); BODY.append(b); await open(b);
field().value = "ABC"; press("board.serve.confirm").fire("click"); await flush();
const send = acts.shift(); assert.strictEqual(send.body.step, "act"); assert.strictEqual(send.body.code, "ABC");  // the code goes with the act step, as ever
advance(690); assert.strictEqual(windows().length, 1); assert.strictEqual(SERVE.busy(), true);
advance(20);
assert.strictEqual(windows().length, 0); assert.strictEqual(SERVE.busy(), false); assert.strictEqual(BODY.classList.contains("has-dialog"), false);
assert.strictEqual(b.disabled, true); assert.strictEqual(b.textContent, "board.serve.working");
assert.strictEqual(SERVE.running("task-one", "approve-plan"), true);
SERVE.act(b, row, item); await flush(); assert.strictEqual(acts.length, 0);   // no second press while it runs
send.ok({done: true}); await flush();
assert.strictEqual(refreshed, 1); assert.strictEqual(b.disabled, false); assert.strictEqual(b.textContent, "Approve plan");
assert.strictEqual(SERVE.running("task-one", "approve-plan"), false);
""")

    def test_a_late_refusal_opens_the_window_again_with_the_typed_code_and_the_reason(self) -> None:
        self.run_js(r"""
const b = button(); BODY.append(b); await open(b);
field().value = "WRONG"; windows()[0].all((n) => n.tag === "input" && n.type === "checkbox")[0].checked = true;
press("board.serve.confirm").fire("click"); await flush();
const send = acts.shift(); advance(800); assert.strictEqual(windows().length, 0);
send.no("the code is not right"); await flush();
assert.strictEqual(windows().length, 1); assert.strictEqual(refreshed, 0);
assert.strictEqual(field().value, "WRONG");                                            // the typed code is still there
assert.ok(windows()[0].textContent.includes("the code is not right"));              // the reason
assert.ok(windows()[0].all((n) => String((n.attrs || {}).title || "").includes("the plan")).length && windows()[0].textContent.includes("type ABC"));   // the same text: the plan's lines are the hover card of "Read the plan" (F31)
assert.strictEqual(windows()[0].all((n) => n.tag === "input" && n.type === "checkbox")[0].checked, true);   // the tick as it was
assert.strictEqual(b.disabled, false); assert.strictEqual(b.textContent, "Approve plan");
assert.strictEqual(press("board.serve.confirm").disabled, false);
// and it can be sent again: a fast success closes the window and refreshes
field().value = "ABC"; press("board.serve.confirm").fire("click"); await flush();
acts.shift().ok({done: true}); await flush(); assert.strictEqual(windows().length, 0); assert.strictEqual(refreshed, 1);
""")

    def test_a_fast_answer_ends_as_it_always_did(self) -> None:
        self.run_js(r"""
const b = button(); BODY.append(b); await open(b);
field().value = "NOPE"; press("board.serve.confirm").fire("click"); await flush();
advance(300); acts.shift().no("not right"); await flush();
assert.strictEqual(windows().length, 1); assert.ok(windows()[0].textContent.includes("not right"));
assert.strictEqual(field().value, "NOPE"); assert.strictEqual(press("board.serve.confirm").disabled, false);
assert.strictEqual(b.disabled, false);            // the button never turned: the window carried the wait
field().value = "ABC"; press("board.serve.confirm").fire("click"); await flush();
advance(100); acts.shift().ok({done: true}); await flush();
assert.strictEqual(windows().length, 0); assert.strictEqual(refreshed, 1); assert.strictEqual(SERVE.busy(), false);
advance(2000); assert.strictEqual(windows().length, 0);   // the timer of the window is gone: nothing opens late
""")

    def test_cancel_is_off_once_confirm_went_out_and_a_refusal_never_lands_in_a_window_that_is_gone(self) -> None:
        self.run_js(r"""
const b = button(); BODY.append(b); await open(b);
field().value = "NOPE"; press("board.serve.confirm").fire("click"); await flush();
assert.strictEqual(press("board.serve.cancel").disabled, true);    // the request is out: Cancel would not take it back
advance(300); acts.shift().no("not right"); await flush();
assert.strictEqual(press("board.serve.cancel").disabled, false);   // refused in the window: Cancel is back
press("board.serve.confirm").fire("click"); await flush();
windows()[0].remove();                                              // the window went away before the answer (closed some other way)
advance(300); acts.shift().no("still not right"); await flush();
assert.strictEqual(windows().length, 1);                            // it comes back: a refusal nobody sees must not happen
assert.ok(windows()[0].textContent.includes("still not right")); assert.strictEqual(field().value, "NOPE");
""")

    def test_pause_and_resume_are_worked_out_behind_with_a_mark_and_a_redrawn_button_says_working(self) -> None:
        self.run_js(r"""
const b = button(); b.setAttribute("data-label", "Pause"); BODY.append(b);
SERVE.act(b, row, {action: "pause"}); await flush();
const p = acts.shift(); assert.strictEqual(p.body.action, "pause"); assert.strictEqual(p.body.step, "act"); assert.deepStrictEqual(calls[0], {act: "pause"});
assert.strictEqual(b.disabled, true); assert.strictEqual(b.textContent, "board.serve.working");     // pending: the click's own frame
SERVE.act(b, row, {action: "pause"}); await flush(); assert.strictEqual(acts.length, 0);            // not twice
p.ok({result: {}}); await flush();
assert.strictEqual(refreshed, 1);
markedNow.add("task-one|pause");                                                                      // the store's mark is on until the row shows it
const redrawn = button(); BODY.append(redrawn); assert.strictEqual(SERVE.running("task-one", "pause", redrawn), true);
assert.strictEqual(redrawn.disabled, true); assert.strictEqual(redrawn.textContent, "board.serve.working");
assert.strictEqual(SERVE.running("task-two", "pause"), false);
markedNow.clear(); assert.strictEqual(SERVE.running("task-one", "pause"), false);
// a refusal: the button has its words back and the reason is told as it always was
const c = button(); c.setAttribute("data-label", "Resume"); c.textContent = "Resume"; BODY.append(c);
SERVE.act(c, row, {action: "resume"}); await flush();
acts.shift().no("the task is not paused"); await flush();
assert.strictEqual(c.disabled, false); assert.strictEqual(c.textContent, "Resume"); assert.ok(windows()[0].textContent.includes("the task is not paused"));
""")

    def test_the_dialogs_of_close_and_archive_and_the_code_window_run_through_actions(self) -> None:
        serve = (WEB / "serve.js").read_text(encoding="utf-8")
        self.assertIn('ACTIONS.call("/api/close"', serve)
        self.assertIn('ACTIONS.call("/api/archive"', serve)
        self.assertIn('ACTIONS.call("/api/act", {...body, step: "act", code', serve)
        self.assertNotIn('post("/api/close", {task: row.name, reason', serve)
        self.assertNotIn('post("/api/archive", body("act"))', serve)

    def test_accept_with_held_calls_goes_on_behind_after_the_second_yes(self) -> None:
        self.run_js(r"""
const b = button(); b.setAttribute("data-label", "Accept and close"); BODY.append(b);
SERVE.act(b, row, {action: "accept"}); await flush();
const p = acts.shift(); assert.strictEqual(p.body.step, "preview");
p.ok({result: {held: [{system: "ado", env: "dev", title: "a call", code: "C1", detail: ""}]}}); await flush();
assert.strictEqual(windows().length, 1); assert.strictEqual(b.disabled, false);
windows()[0].all((n) => n.tag === "button" && n.set.has("primary"))[0].fire("click"); await flush();
const send = acts.shift(); assert.strictEqual(send.body.void, true); assert.deepStrictEqual(send.body.voids, ["C1"]);
advance(800); assert.strictEqual(windows().length, 0); assert.strictEqual(SERVE.busy(), false); assert.strictEqual(b.disabled, true);
send.no("a call changed"); await flush();
assert.strictEqual(windows().length, 1); assert.ok(windows()[0].textContent.includes("a call changed")); assert.strictEqual(b.disabled, false);
""")

    def test_batch_c_the_rest_of_the_buttons_run_through_actions_and_the_waiting_ones_stay_as_they_were(self) -> None:
        def page(name: str) -> str:
            return (WEB / name).read_text(encoding="utf-8")

        moved = {"desk.js": ["/api/compact", "/api/title", "/api/setting", "/api/chatconfig", "/api/resume", "/api/tell", "/api/fileop"], "super.js": ["/api/compact", "/api/resume", "/api/title", "/api/autorun/stop"],
                 "autorun.js": ["/api/autorun/stop", "/api/autorun/answers"], "subagents.js": ["/api/subagents"],  # F47: autorun is switched on in the Subagents window, through /api/subagents "live.js": ["/api/bgstop"], "run.js": ["/api/run", "/api/send"], "reply.js": ["/api/resume"], "lobby.js": ["/api/making"], "readyui.js": ["/api/hook-ack", "/api/integrity"],
                 "board.js": ["/api/void", "/api/act"], "dock.js": ["/api/skill"], "settings.js": ["/api/setup"], "serve.js": ["/api/send"]}
        for name, paths in moved.items():
            text = page(name)
            for path in paths:
                self.assertRegex(text, r'ACTIONS\.(call|raw)\("' + path + '"', (name, path))
        for name, path in (("desk.js", "/api/compact"), ("desk.js", "/api/title"), ("desk.js", "/api/resume"), ("desk.js", "/api/tell"), ("live.js", "/api/bgstop"), ("autorun.js", "/api/autorun/stop"), ("board.js", "/api/void"), ("lobby.js", "/api/making")):
            self.assertNotIn('SERVE.post("' + path + '"', page(name), (name, path))
        self.assertIn('ask("/api/setting", {task, id: model.value, thinking: level.value, context}, {act: "setting"})', page("chat.js"))  # `ask` takes the mark: actions.js
        self.assertNotIn('"/api/autorun/on"', page("autorun.js"))  # F47: autorun is switched on through /api/subagents (subagents.js); no Start form, no code
        self.assertIn('SERVE.post("/api/autorun/on", {task: ctx.task, step: "preview"})', page("subagents.js"))  # the preview (the model lists of the three picks) is a read
        self.assertIn('op === "raw" ? SERVE.post("/api/fileop"', page("desk.js"))  # reading a file is a read
        self.assertIn('body.op !== "list" ? ACTIONS.call("/api/draft"', page("desk.js"))
        for text in ("desk.js", "super.js", "dock.js", "run.js", "settings.js", "board.js"):  # the existing word, and no new message key
            self.assertIn('t("waits.intent.saving")' if text == "settings.js" else 't("board.serve.working")', page(text), text)  # step 51: a save of Settings says "Saving…" (the class-2 look)
        # what must be answered before the page can go on stays as it was: the answer's content is drawn, or the pairing, the restart or a picker is the point
        for name, path in (("reply.js", "/api/unqueue"), ("chat.js", "/api/undo"), ("rounds.js", "/api/rewind"), ("task.js", "/api/verdict"), ("task.js", "/api/export"), ("desk.js", "/api/inbox"), ("desk.js", "/api/intake"),
                           ("servers.js", "/api/connections"), ("machine.js", "/api/machine"), ("wizard.js", "/api/language"), ("shell.js", "/api/reboard"), ("stop.js", "/api/shutdown"), ("wall.js", "/api/wallpick"), ("wall.js", "/api/wallfolder"),
                           ("term.js", "/api/term"), ("settings.js", "/api/gh"), ("workbench.js", "/api/super/recharge")):
            self.assertNotRegex(page(name), r'ACTIONS\.(call|raw|run)\([^)]{0,40}"' + path + '"', (name, path))
        self.assertIn('"actions.js"', (WEB.parent / "taskhtml.py").read_text(encoding="utf-8").split('build("setup.html"')[1].split("\n")[0])  # the setup page uses readyui.js and dock.js, which now call it

    def test_the_save_of_a_settings_page_answers_at_once(self) -> None:
        # the newcomer walk of 3b: Settings > You > Save stayed "Save" and clickable while a slow save ran (the page's own call, not one worked out behind)
        text = (WEB / "settings.js").read_text(encoding="utf-8")
        start = text.index("function wizardMount(")  # (front-end rework) the page's Save is made in wizardMount: You and Copilot share one place
        part = text[start:text.index("function wizardSection(", start)]
        self.assertIn('saving = true; button.disabled = true; button.textContent = t("waits.intent.saving");', part)
        self.assertIn("Promise.resolve(main.go()).then(back, back);", part)
        self.assertIn('disabled: saving ? "disabled" : null}, t(saving ? "waits.intent.saving" : "settings.save")', part)  # a footer drawn again while it saves (a keystroke) stays "Working…" (round 2 of the breaker)

    def test_the_buttons_of_the_page_ask_the_registry(self) -> None:
        common = (WEB / "common.js").read_text(encoding="utf-8")
        self.assertIn("SERVE.running(row.name, item.action, button)", common)
        serve = (WEB / "serve.js").read_text(encoding="utf-8")
        self.assertNotIn("busy = true", serve.split("function act(")[1].split("function codeWindow")[0])  # the preview does not freeze the page
        self.assertIn("SERVE.running(item.task, \"accept\", button)", (WEB / "super.js").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
