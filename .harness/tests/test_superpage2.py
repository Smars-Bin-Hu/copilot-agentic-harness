"""The page of the super agent, step 22: what it changed in its home and has learned (supergrow.js), the tray, the follow-up lines and the block "While you were away" (superloop.js), the page Today (superday.js),
the correction in the input (super.js), and the one call this step added (`/api/super/loops`, `Loops.drop`).
The words are checked by reading the page files; the drawing is run in node with the real files, the real message table and a small fake DOM."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import support  # noqa: F401 - puts the engine on the path
from modules.task import boardserve, superjournal, superloops

HERE = Path(__file__).resolve().parent
WEB = HERE.parent / "engine" / "modules" / "task" / "web"
CORE = HERE.parent / "engine" / "core"
REGISTRY = HERE.parent / "registry.json"
NODE = shutil.which("node")
FILES = ("supergrow.js", "superlines.js", "superloop.js", "superday.js")


def source(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


def tables() -> list:
    return [json.loads((CORE / f"messages.{lang}.json").read_text(encoding="utf-8")) for lang in ("en", "zh")]


class PageWordsTests(unittest.TestCase):
    def test_every_key_the_new_files_name_is_in_both_languages(self) -> None:
        for name in (*FILES, "super.js"):
            used = set(re.findall(r'"(super\.(?:grow|lines|loop|away|day)\.[a-z0-9.\-]+)"', source(name)))
            for table in tables():
                for key in used:
                    if key.endswith("."):  # a prefix the code completes (`super.day.act.` + the action): a key of it must exist
                        self.assertTrue(any(one.startswith(key) for one in table), f"{name}: {key}")
                    else:
                        self.assertIn(key, table, f"{name}: {key}")

    def test_every_action_the_board_can_press_has_plain_words_in_the_diary_1_9_2(self) -> None:
        """U15: the rows of Today say what happened in words, never the name of the action ("guardon"). Every act of the page's table (actions.js), of `/api/act` and of the paths has a key in both languages."""
        from modules.task import boardacts
        names = set(re.findall(r'(?:^|[ ,{])"?([a-z][a-z \-]*)"?: \{cls:', source("actions.js").split("const TABLE = {", 1)[1].split("};", 1)[0]))
        names |= set(boardacts.ACT_ACTIONS) | {act for act, _cls in boardacts.CLASS_OF_ACT.values()} | {act for act, _cls in boardacts.CLASS_OF_PATH.values()}
        self.assertGreater(len(names), 40)  # the table was read
        for table in tables():
            for name in sorted(names):
                key = "super.day.act." + name.strip().replace(" ", "-")
                self.assertIn(key, table, name)
                self.assertNotRegex(table[key], r"^[a-z]+$", f"{key} reads like an internal name")
            self.assertIn("super.day.act.other", table)
        code = source("superday.js")
        self.assertNotIn("board.action.", code)  # the button words ("Approve plan") are not the words of what happened
        self.assertIn('t("super.day.act.other")', code)

    def test_the_two_tables_keep_the_same_keys_and_placeholders(self) -> None:
        en, zh = tables()
        for key in en:
            if re.match(r"super\.(grow|lines|loop|away|day)\.", key):
                self.assertIn(key, zh, key)
                self.assertEqual(sorted(re.findall(r"\{\w+\}", en[key])), sorted(re.findall(r"\{\w+\}", zh[key])), key)

    def test_no_chinese_no_has_no_second_clock_and_no_store_rows(self) -> None:
        for name in (*FILES, "supergrow.css", "super.js", "superfeed.js"):
            self.assertIsNone(re.search("[一-鿿]", source(name)), name)
        for name in (*FILES, "supergrow.css"):
            self.assertNotIn(":has(", source(name), name)
        for name in FILES:
            text = source(name)
            self.assertNotIn("setInterval(", text, name)  # one clock rule: superfeed.js owns the only one; the minute of superloop.js is a setTimeout chain
            self.assertNotIn("STORE.rows()", text, name)
            self.assertNotIn("pollEvery", text, name)
        self.assertEqual(source("superfeed.js").count("setInterval("), 1)

    def test_the_calls_the_new_files_make(self) -> None:
        self.assertEqual(re.findall(r'SERVE\.post\("([^"]+)"', source("supergrow.js")), ["/api/super/learned"])
        self.assertEqual(re.findall(r'SERVE\.(?:post|call)\("([^"]+)"', source("superloop.js")), ["/api/super/loops", "/api/super/seen"])
        self.assertEqual(re.findall(r'SERVE\.(?:post|call)\("([^"]+)"', source("superday.js")), ["/api/super/day"])
        contract = json.loads((HERE / "data" / "board_contract.json").read_text(encoding="utf-8"))
        for path in ("/api/super/loops", "/api/super/learned", "/api/super/seen", "/api/super/day"):
            self.assertIn(path, contract["routes"]["post"] if "post" in contract.get("routes", {}) else json.dumps(contract), path)

    def test_the_files_are_loaded_in_the_order_they_need(self) -> None:
        page = (HERE.parent / "engine" / "modules" / "task" / "taskhtml.py").read_text(encoding="utf-8")
        self.assertIn('"supergrow.js", "superlines.js", "superloop.js", "superday.js", "superfeed.js", "super.js"', page)  # the files super.js calls come before it
        self.assertIn("SUPERGROW_CSS", page)

    def test_super_js_wires_the_pieces(self) -> None:
        page = source("super.js")
        for part in ("SUPERGROW.bind(", "SUPERLOOP.bind(", "SUPERDAY.bind(", "SUPERFEED.listen(", "SUPERGROW.settle(talk)", "SUPERLINES.bind(", "SUPERLINES.settle(talk)", "SUPERLOOP.settle(talk, result)", "SUPERLOOP.show()", "SUPERLOOP.hide()", "SUPERDAY.button", "ROBOT.svg("):
            self.assertIn(part, page, part)
        self.assertIn("body = {text: typed, redo};", page)  # the correction: the words and the change go to `/api/super/ask`
        self.assertIn("SUPERGROW.corrected(redo)", page)

    def test_the_server_knows_the_call_and_the_tests_are_registered(self) -> None:
        self.assertIn("/api/super/loops", boardserve.KNOWN_POST)
        self.assertIn("/api/super/clean", boardserve.KNOWN_POST)  # 1.9.27: the clean-up of the handled lines changes the journal: not a read, the paired browser only
        self.assertNotIn("/api/super/clean", boardserve.READ_ONLY)
        self.assertNotIn("/api/super/loops", boardserve.READ_ONLY)  # it changes the follow-up book
        text = (HERE.parent / "engine" / "modules" / "task" / "boardserve.py").read_text(encoding="utf-8")
        self.assertIn('if path == "/api/super/loops":', text)
        self.assertRegex(text[text.index('if path == "/api/super/loops":'):][:400], r"board\.paired\(self\.token\(\)\)")
        self.assertIn(".harness/tests/test_superpage2.py", REGISTRY.read_text(encoding="utf-8"))


class DropTests(unittest.TestCase):
    def make(self) -> tuple:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        clock = {"now": datetime(2026, 11, 30, 10, 0, tzinfo=timezone.utc)}
        return Path(folder.name), superloops.Loops(Path(folder.name), lambda: clock["now"])

    def test_the_person_stops_waiting(self) -> None:
        root, book = self.make()
        first = book.open_follow("beta-build", "done")["id"]
        second = book.open_follow("orders-load", "done")["id"]
        self.assertEqual(book.drop(first), {"ok": True})
        self.assertEqual([one["id"] for one in book.summary()["items"]], [second])
        lines = superjournal.read(root, "2026-11-30")["lines"]
        ended = [line for line in lines if line.get("kind") == "loop" and line.get("state") == "dropped"]
        self.assertEqual([(line["id"], line.get("why"), line["task"]) for line in ended], [(first, "person", "beta-build")])
        self.assertEqual(book.outbox, [])  # no line in the chat: the person did it themselves

    def test_a_loop_that_is_gone_or_a_word_that_is_not_an_id_is_refused(self) -> None:
        _root, book = self.make()
        loop = book.open_follow("beta-build", "done")["id"]
        self.assertEqual(book.drop("L99"), {"ok": False, "why": "gone"})
        self.assertEqual(book.drop(""), {"ok": False, "why": "gone"})
        self.assertEqual(book.drop(None), {"ok": False, "why": "gone"})
        self.assertEqual(book.drop(loop), {"ok": True})
        self.assertEqual(book.drop(loop), {"ok": False, "why": "gone"})  # twice is no second journal line


PRELUDE = r"""
const assert = require("assert"), fs = require("fs");
const W = process.argv[2], TEXT = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
class Text { constructor(text) { this.text = text; this.parentNode = null; } get textContent() { return this.text; } set textContent(v) { this.text = v; } remove() { if (this.parentNode) this.parentNode.children = this.parentNode.children.filter((k) => k !== this); this.parentNode = null; } }
class El {
  constructor(tag, attrs) { this.tag = tag; this.attrs = attrs || {}; this.className = this.attrs.class || ""; this.children = []; this.parentNode = null; this.hidden = this.attrs.hidden !== undefined; this.style = {}; this.dataset = {}; this.disabled = Boolean(this.attrs.disabled); this.listeners = {}; }
  get isConnected() { return true; }
  get title() { return this.attrs.title || ""; }
  set title(v) { this.attrs.title = v; }
  _adopt(kid) { if (kid.parentNode) kid.parentNode.children = kid.parentNode.children.filter((k) => k !== kid); kid.parentNode = this; }
  append(...kids) { for (const kid of kids.flat(Infinity)) { if (kid === null || kid === undefined || kid === false) continue; const node = typeof kid === "object" ? kid : new Text(String(kid)); this._adopt(node); this.children.push(node); } }
  replaceChildren(...kids) { for (const k of this.children) k.parentNode = null; this.children = []; this.append(...kids); }
  remove() { if (this.parentNode) this.parentNode.children = this.parentNode.children.filter((k) => k !== this); this.parentNode = null; }
  addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
  click() { if (this.disabled) return; for (const fn of this.listeners.click || []) fn({preventDefault() {}, stopPropagation() {}, target: this}); }
  setAttribute(k, v) { this.attrs[k] = v; }
  getAttribute(k) { return this.attrs[k] === undefined ? null : this.attrs[k]; }
  get classList() { const el = this; const list = () => el.className.split(" ").filter(Boolean); return {contains: (c) => list().includes(c), add(c) { if (!list().includes(c)) el.className = list().concat(c).join(" "); }, remove(c) { el.className = list().filter((x) => x !== c).join(" "); }, toggle(c, on) { const has = list().includes(c); if (on && !has) el.className = list().concat(c).join(" "); if (!on && has) el.className = list().filter((x) => x !== c).join(" "); }}; }
  get textContent() { return this.children.map((k) => k.textContent).join(""); }
  set textContent(v) { this.children = []; this.append(v); }
  all(test, out) { out = out || []; if (test(this)) out.push(this); for (const kid of this.children) if (kid.all) kid.all(test, out); return out; }
  byClass(c) { return this.all((el) => el.classList.contains(c)); }
}
const h = (tag, attrs, ...kids) => { const el = new El(tag, attrs); el.append(...kids); return el; };
const t = (key, values) => (Object.prototype.hasOwnProperty.call(TEXT, key) ? TEXT[key] : key).replace(/\{(\w+)\}/g, (w, n) => (values && n in values ? String(values[n]) : w));
const clock = (s) => Math.round(s / 60) + " min";
const when = (stamp, from, to) => String(stamp || "").slice(from, to).replace("T", " ");
const timeWords = (stamp) => String(stamp || "").slice(11, 16), timeFull = (stamp) => String(stamp || ""), timeSpan = (stamp, cls) => h("span", {class: cls || null}, timeWords(stamp));
const posts = [];
const reply = (path, body) => new Promise((ok, no) => posts.push({path, body, ok, no}));
const SERVE = {post: reply, call: (path, body) => reply(path, body)};
const document = {hidden: false, body: h("body"), addEventListener() {}, documentElement: {lang: "en"}};
const settle = () => new Promise((r) => setImmediate(r));
const copyCommand = () => {};
const MDLITE = (() => { const all = fs.readFileSync(W + "/common.js", "utf8"), from = all.indexOf("const MDLITE = "); return new Function("h", "t", "copyCommand", all.slice(from, all.indexOf("\n})();", from) + 6) + "\nreturn MDLITE;")(h, t, copyCommand); })();  // the board's own
const uiIcon = (name, size) => h("svg", {class: "ico " + name});  // 1.9.2 (R3): the result of a row is an icon
function load(file, name, extra) {
  const make = new Function("h", "t", "clock", "when", "SERVE", "document", "SUPERFEED", "TEXT", "Date", "uiIcon", "timeWords", "timeFull", "timeSpan", "MDLITE", fs.readFileSync(W + "/" + file, "utf8") + "\nreturn " + name + ";");
  return make(h, t, clock, when, SERVE, document, extra || {}, TEXT, Date, uiIcon, timeWords, timeFull, timeSpan, MDLITE);
}
function loadWith(file, name, globals) {
  const names = Object.keys(globals);
  const make = new Function("h", "t", "clock", "when", "SERVE", "document", "timeWords", "timeFull", "timeSpan", "MDLITE", ...names, fs.readFileSync(W + "/" + file, "utf8") + "\nreturn " + name + ";");
  return make(h, t, clock, when, SERVE, document, timeWords, timeFull, timeSpan, MDLITE, ...names.map((key) => globals[key]));
}
"""


@unittest.skipUnless(NODE, "node is not installed")
class PageDrawingTests(unittest.TestCase):
    def run_js(self, body: str) -> None:
        with tempfile.TemporaryDirectory() as folder:
            words = Path(folder) / "words.json"
            words.write_text(json.dumps(tables()[0]), encoding="utf-8")
            file = Path(folder) / "check.js"
            file.write_text(PRELUDE + "\n(async () => {\n" + body + "\n})().then(() => console.log('ok'), (e) => { console.error(e); process.exit(1); });\n", encoding="utf-8")
            done = subprocess.run([NODE, str(file), str(WEB), str(words)], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)

    def test_the_home_line_says_what_changed_and_undo_and_redo_call_the_board_not_the_agent(self) -> None:
        self.run_js(r"""
const G = load("supergrow.js", "SUPERGROW");
const env = {redraws: 0, refreshes: 0, corrected: []};
G.bind({redraw: () => { env.redraws += 1; }, refresh: () => { env.refreshes += 1; }, correct: (change, say) => env.corrected.push([change, say])});
const home = (state) => ({id: "m:agent", role: "agent", text: "ok", home: {change: "H4", say: "Reports: errors first.", counts: {set: 1, add: 1, drop: 0}, skipped: [{op: "add", id: "weekly/SKILL.md", code: "long", why: "too long"}], state,
  items: [{op: "set", id: "R1", shelf: "rule", tag: "report", before_tag: "always", before: "One by one.", after: "Errors first."}, {op: "add", id: "fact-0002", shelf: "fact", tag: "", before_tag: "", before: null, after: "No releases on Friday."}]}});
let node = G.line(home("applied"));
let text = node.textContent;
for (const part of ["Changed its home:", "Reports: errors first.", "1 changed", "1 added", "Undo", "Correct", "1 part not written: too long"]) assert.ok(text.includes(part), part + " in " + text);
assert.ok(!text.includes("R1") && !text.includes("fact-0002") && !text.includes("H4"), text);  // no ids, no file names on the surface
assert.strictEqual(node.byClass("sg-diff").length, 0);  // closed: before and after are one click away
node.byClass("sg-sum")[0].click();
node = G.line(home("applied"));
text = node.textContent;
for (const part of ["One by one.", "Errors first.", "No releases on Friday.", "House rules", "Remembered", "always → when reporting"]) assert.ok(text.includes(part), part + " in " + text);
assert.strictEqual(node.byClass("sg-b").length, 1);  // the removed words are only where there was something before
// Undo: the board's call, no ask
node.byClass("sg-btn").find((b) => b.textContent === "Undo").click();
assert.deepStrictEqual(posts.map((p) => [p.path, p.body]), [["/api/super/learned", {op: "undo", change: "H4"}]]);
posts[0].ok({ok: true, change: "H4", state: "undone"});
await settle(); await settle();
assert.strictEqual(env.refreshes, 1);
node = G.line(home("applied"));  // a talk that is a moment behind: the page keeps what the board said
text = node.textContent;
assert.ok(text.includes("Undone") && text.includes("Redo") && !text.includes("Correct"), text);
assert.ok((node.className.includes("sfd") ? node.children[0] : node).className.includes("undone"));  // F12: a finished change is wrapped in its countdown box
posts.length = 0;
node.byClass("sg-btn").find((b) => b.textContent === "Redo").click();
assert.deepStrictEqual(posts.map((p) => p.body), [{op: "redo", change: "H4"}]);
posts[0].no(Object.assign(new Error("x"), {data: {reason: "the item was changed after that"}}));
await settle(); await settle();
node = G.line(home("undone"));
assert.ok(node.textContent.includes("Not done: the item was changed after that"), node.textContent);
// Correct hands the change and its words to the input; a sent correction turns the button into a mark
node = G.line(home("applied"));
node.byClass("sg-btn").find((b) => b.textContent === "Correct").click();
assert.deepStrictEqual(env.corrected, [["H4", "Reports: errors first."]]);
G.corrected("H4");
node = G.line(home("applied"));
assert.ok(node.textContent.includes("Corrected, see below") && !node.byClass("sg-btn").some((b) => b.textContent === "Correct"));
assert.strictEqual(G.line({id: "x", role: "agent", text: "plain"}), null);
assert.notStrictEqual(G.sig(home("applied")), G.sig(home("undone")));
""")

    def test_the_learned_button_shows_for_a_home_that_holds_only_names_or_routines(self) -> None:
        self.run_js(r"""
const G = load("supergrow.js", "SUPERGROW");
G.bind({redraw() {}, refresh() {}, correct() {}});
G.start();
assert.strictEqual(posts[0].path, "/api/super/learned");
posts[0].ok({ok: true, shelves: {rule: [], fact: [], skill: []}, names: [], routines: []});
await settle(); await settle();
assert.strictEqual(G.button.hidden, true, "nothing learned: no button");
posts.length = 0;
// a name was noted: the talk carries a `name` line; the button asks again and shows
G.settle({messages: [], lines: [{id: "l-1", kind: "name", ref: "the login one", task: "login-fix"}]});
assert.strictEqual(posts.length, 1, "a new name line asks for the counts again");
posts[0].ok({ok: true, shelves: {rule: [], fact: [], skill: []}, names: [{ref: "the login one", task: "login-fix", picked: 2, since: ""}], routines: []});
await settle(); await settle();
assert.strictEqual(G.button.hidden, false, "a home with one name only: the panel is reachable");
posts.length = 0;
G.settle({messages: [], lines: [{id: "l-1", kind: "name"}]});  // the same line again: no new call
assert.strictEqual(posts.length, 0);
// only a routine
G.settle({messages: [], lines: [{id: "l-1", kind: "name"}, {id: "l-2", kind: "routine"}]});
posts[0].ok({ok: true, shelves: {rule: [], fact: [], skill: []}, names: [], routines: [{name: "wrap-up", steps: ["pause"], state: "on", uses: 3}]});
await settle(); await settle();
assert.strictEqual(G.button.hidden, false, "a home with one routine only");
""")

    def test_the_lines_the_board_puts_in_the_chat_call_the_board_and_never_the_agent(self) -> None:
        self.run_js(r"""
const G = load("supergrow.js", "SUPERGROW");
const env = {placed: [], refreshes: 0, fronted: []};
G.bind({redraw() {}, refresh() {}, correct() {}});
const S = loadWith("superlines.js", "SUPERLINES", {SUPERGROW: G, SUPERFEED: {stepRows: (items) => items.map((one) => h("div", {class: "sf-row"}, one.action + ":" + one.status))}});
S.bind({front: (task) => env.fronted.push(task), refresh: () => { env.refreshes += 1; }, place: (node, at) => env.placed.push([node, at]), rows: () => [{status: "open", name: "login-fix"}, {status: "closed", name: "old-one"}, {status: "open", task: "orders-load"}]});
const line = (kind, extra) => Object.assign({id: "l-" + kind, kind, at: "2026-11-30T10:00:00+0000", text: kind + " text"}, extra);
const talk = (more) => Object.assign({lines: [], routines: []}, more);
S.settle(talk({lines: [
  line("edit", {file: "INSTRUCTIONS.md", what: "changed", acts: false, can: true, restore: {op: "restore-written", file: "INSTRUCTIONS.md"}, trust: null, text: "You edited INSTRUCTIONS.md, or it changed elsewhere."}),
  line("name", {ref: "the login one", task: "login-fix", live: true, undo: {op: "unname", ref: "the login one"}, text: "Noted: 'the login one' = login-fix"}),
  line("review", {item: "R1", shelf: "rule", said: "Errors first.", review: "2026-11-01", open: true, keep: {op: "keep", item: "R1"}, drop: {op: "delete", item: "R1"}, text: "Still want: 'Errors first.'?"}),
  line("learn", {from: "tidy", change: "H5", tidied: 2, learned: 1, routines: ["wrap-up"], state: "applied", items: [{op: "set", id: "R1", shelf: "rule", tag: "always", before: "a", after: "b"}, {op: "add", id: "wrap-up/SKILL.md", shelf: "skill", tag: "", before: null, after: "x"}], undo: {op: "undo", change: "H5"}, redo: null, text: "Tidied 2, learned 1 routines."}),
]}));
assert.strictEqual(env.placed.length, 4);
const text = (i) => env.placed[i][0].textContent;
assert.ok(text(0).includes("You changed its house rules outside the board") && !text(0).includes("INSTRUCTIONS.md") && text(0).includes("Restore what it last wrote") && !text(0).includes("Trust"), text(0));
assert.ok(text(1).includes("Noted: 'the login one' = login-fix") && text(1).includes("Undo"), text(1));
assert.ok(text(2).includes("Still want") && text(2).includes("Keep") && text(2).includes("Drop"), text(2));
assert.ok(text(3).includes("Tidy-up:") && text(3).includes("Merged 2 rules. Learned a routine: wrap-up") && text(3).includes("Undo") && text(3).includes("Correct"), text(3));  // the home line, another lead
const press = (node, label) => node.byClass("sg-btn").find((b) => b.textContent === label).click();
const answer = async (body) => {  // the call; the list the page asks for after it is answered with an error (the counts are not what this checks)
  await settle();
  const at = posts.findIndex((one) => one.body.op !== "list");
  const one = posts.splice(at, 1)[0];
  assert.deepStrictEqual(one.body, body);
  one.ok({ok: true, change: "H9"});
  await settle(); await settle();
  for (const rest of posts.splice(0)) rest.ok({ok: false});
};
posts.length = 0;
press(env.placed[0][0], "Restore what it last wrote");
await answer({op: "restore-written", file: "INSTRUCTIONS.md"});
assert.ok(text(0).includes("Restored") && !text(0).includes("Restore what it last wrote"), text(0));
press(env.placed[1][0], "Undo");
await answer({op: "unname", ref: "the login one"});
assert.ok(text(1).includes("Removed"), text(1));
press(env.placed[2][0], "Drop");
await answer({op: "delete", item: "R1"});
assert.ok(text(2).includes("Dropped") && text(2).includes("Bring back"), text(2));
press(env.placed[2][0], "Bring back");
await answer({op: "undo", change: "H9"});
assert.ok(text(2).includes("Keep") && text(2).includes("Drop") && !text(2).includes("Dropped"), text(2));  // brought back: the choice is open again
press(env.placed[3][0], "Undo");
await answer({op: "undo", change: "H5"});
assert.ok(env.refreshes >= 4, String(env.refreshes));
// the same talk again draws nothing new; a line whose state moved is drawn in place; a refusal says why under the line
S.settle(talk({lines: [line("edit", {id: "l-edit2", file: "names.json", what: "changed", acts: true, restore: null, trust: {op: "trust-names"}, text: "names.json changed elsewhere."})]}));
assert.strictEqual(env.placed.length, 5);
posts.length = 0;
press(env.placed[4][0], "Trust");
await settle();
posts.splice(posts.findIndex((one) => one.body.op !== "list"), 1)[0].no(Object.assign(new Error("x"), {data: {reason: "could not be done"}}));
await settle(); await settle();
assert.ok(text(4).includes("Not done: could not be done"), text(4));
S.settle(talk({lines: [line("name", {ref: "the login one", task: "login-fix", live: false, undo: null, text: "Noted: 'the login one' = login-fix"})]}));
assert.strictEqual(env.placed.length, 5);
S.settle(talk({lines: [line("learn", {id: "l-learn2", from: "counted", change: "H6", state: "gone", items: [], undo: null, redo: null, text: "I noted a rule."})]}));
assert.ok(text(5).includes("I noted a rule.") && !text(5).includes("Undo"), text(5));
""")

    def test_a_routine_card_one_button_its_result_and_the_quick_buttons(self) -> None:
        self.run_js(r"""
const G = load("supergrow.js", "SUPERGROW");
G.bind({redraw() {}, refresh() {}, correct() {}});
const env = {placed: [], refreshes: 0};
const S = loadWith("superlines.js", "SUPERLINES", {SUPERGROW: G, SUPERFEED: {stepRows: (items) => items.map((one) => h("div", {class: "sf-row"}, one.action + ":" + one.status))}});
S.bind({front() {}, refresh: () => { env.refreshes += 1; }, place: (node, at) => env.placed.push([node, at]), rows: () => [{status: "open", name: "login-fix"}, {status: "closed", name: "old-one"}, {status: "open", task: "orders-load"}]});
const go = {op: "routine-go", name: "wrap-up", task: "login-fix", card: "k-1"};
const card = {id: "l-card", kind: "routine", at: "2026-11-30T10:00:00+0000", name: "wrap-up", task: "login-fix", steps: ["accept", "save report", "archive"], state: "card", card: "k-1", open: true, go, text: "wrap-up on login-fix"};
const routines = [{name: "wrap-up", text: "Wrap up a task.", steps: ["accept", "save report", "archive"], state: "trial", uses: 1}, {name: "old", text: "", steps: ["pause", "resume"], state: "archived", uses: 0}];
S.settle({lines: [card], routines});
const node = env.placed[0][0];
assert.ok(node.textContent.includes("Routine wrap-up") && node.textContent.includes("login-fix") && node.textContent.includes("Do these steps"), node.textContent);
assert.deepStrictEqual(node.byClass("sl-steps")[0].children.map((li) => li.textContent), ["Accept and close", "Save report", "Archive"]);
assert.strictEqual(node.byClass("sg-btn").length, 1);  // one button for all the steps
posts.length = 0;
node.byClass("sg-btn")[0].click();
assert.deepStrictEqual(posts.map((p) => [p.path, p.body]), [["/api/super/learned", go]]);
posts[0].ok({ok: true, how: "ran"});
await settle(); await settle();
assert.ok(node.textContent.includes("Done") && !node.textContent.includes("Do these steps"), node.textContent);
// the result: its rows come from superfeed.js, the line is the one the talk gave
const ran = {id: "l-ran", kind: "routine", at: "2026-11-30T10:01:00+0000", name: "wrap-up", task: "login-fix", steps: card.steps, state: "ran", card: "k-1", did: [{action: "accept", status: "done"}, {action: "save report", status: "held"}], text: "x"};
S.settle({lines: [{...card, open: false, go: null}, ran], routines});
assert.strictEqual(env.placed.length, 2);
const result = env.placed[1][0];
assert.ok(result.textContent.includes("Did routine wrap-up") && result.textContent.includes("accept:done") && result.textContent.includes("save report:held"), result.textContent);
assert.strictEqual(result.dataset.task, "login-fix");
assert.strictEqual(node.textContent, "");  // its result is in the chat now: the steps are told once, the card is not drawn any more
// a card nobody can press any more
S.settle({lines: [{...card, id: "l-old", card: "k-0", open: false, go: null}], routines});
assert.ok(env.placed[2][0].textContent.includes("Not available"), env.placed[2][0].textContent);
// the quick buttons: only routines that are not archived; a click lists the open tasks; a task is the call
const buttons = S.quick.byClass("sl-routine");
assert.deepStrictEqual(buttons.map((b) => b.textContent), ["wrap-up…"]);
assert.strictEqual(S.quick.hidden, false);
posts.length = 0;
buttons[0].click();
const pop = S.quick.byClass("sl-pop")[0];
assert.strictEqual(pop.hidden, false);
assert.deepStrictEqual(pop.byClass("sl-poptask").map((b) => b.textContent), ["login-fix", "orders-load"]);  // open tasks only
pop.byClass("sl-poptask")[1].click();
assert.deepStrictEqual(posts.map((p) => [p.path, p.body]), [["/api/super/learned", {op: "routine", name: "wrap-up", task: "orders-load"}]]);
posts[0].ok({ok: true, how: "card"});
await settle(); await settle();
assert.ok(env.refreshes >= 2);
S.settle({lines: [], routines: []});
assert.strictEqual(S.quick.hidden, true);
// the card of a proposal in an answer
const proposal = {kind: "routine", ok: true, name: "wrap-up", task: "login-fix", steps: ["accept", "archive"], trial: true, card: "t4:0"};
const under = S.card(proposal);
assert.ok(under.textContent.includes("Do these steps"));
assert.strictEqual(S.card({kind: "routine", ok: false, name: "x", task: "y"}), null);
assert.strictEqual(S.card({...proposal, trial: false}), null);
""")

    def test_a_change_that_was_corrected_says_so_and_the_correction_says_what_it_corrects(self) -> None:
        self.run_js(r"""
const G = load("supergrow.js", "SUPERGROW");
G.bind({redraw() {}, refresh() {}, correct() {}});
const home = (extra) => ({id: "m:agent", role: "agent", text: "ok", home: Object.assign({change: "H1", say: "Errors first.", counts: {set: 1, add: 0, drop: 0}, skipped: [], state: "applied", items: [], redo_of: "", fixed_by: []}, extra)});
let node = G.line(home({fixed_by: ["H2"]}));
assert.ok(node.textContent.includes("Corrected, see below") && node.textContent.includes("Undo") && !node.byClass("sg-btn").some((b) => b.textContent === "Correct"), node.textContent);
node = G.line(home({change: "H2", redo_of: "H1"}));
assert.ok(node.textContent.includes("Corrects an earlier change") && node.byClass("sg-btn").some((b) => b.textContent === "Correct"), node.textContent);
assert.notStrictEqual(G.sig(home({fixed_by: ["H2"]})), G.sig(home({})));
""")

    def test_a_block_with_nothing_written_says_so(self) -> None:
        self.run_js(r"""
const G = load("supergrow.js", "SUPERGROW");
G.bind({redraw() {}, refresh() {}, correct() {}});
const node = G.line({id: "m:agent", role: "agent", text: "ok", home: {change: null, say: "", counts: {set: 0, add: 0, drop: 0}, skipped: [{op: "add", id: "", code: "bad", why: "the change block could not be read"}], items: [], state: "applied"}});
assert.ok(node.textContent.includes("nothing was written") && node.textContent.includes("the change block could not be read"), node.textContent);
assert.strictEqual(node.byClass("sg-btn").length, 0);
""")

    def test_the_tray_the_follow_up_lines_and_the_away_block(self) -> None:
        self.run_js(r"""
const L = load("superloop.js", "SUPERLOOP");
const env = {fronted: [], placed: [], tops: [], refreshes: 0};
L.bind({front: (task) => env.fronted.push(task), refresh: () => { env.refreshes += 1; }, place: (node, at) => env.placed.push([node, at]), top: (node) => env.tops.push(node)});
const loop = (id, task, wait, overdue) => ({id, task, wait, opened: new Date(Date.now() - 600000).toISOString(), due: wait === "time" ? new Date(Date.now() + 3600000).toISOString() : "", overdue});  // the time follow-up is due after the others were opened: the rows are sorted by time (a fixed day here broke the order once that day had passed)
// 0, then 3 (one late): letters, the number, the words on hover
assert.strictEqual(L.tray.hidden, true);  // nothing to follow up: the head does not show it
assert.ok(L.tray.title.includes("Super is not waiting for anything"), L.tray.title);
const notes = [{id: "n1", task: "orders-load", kind: "loop-late", said: "40", at: "2026-11-30T11:20:00Z", handled: false}, {id: "n2", task: "login-fix", kind: "loop-reply", said: "Fixed, wait for your accept.", at: "2026-11-30T10:42:00Z", handled: true},
  {id: "n3", task: "beta-build", kind: "loop-done", said: "", at: "2026-11-30T10:00:00Z", handled: true}, {id: "n4", task: "x", kind: "wait", said: "", at: "", handled: false}];
L.settle({loops: {open: 3, overdue: 1, items: [loop("L1", "orders-load", "reply", true), loop("L2", "beta-build", "done", false), loop("L3", "invoice-sync", "time", false)]}}, {notes: {items: notes}});
assert.strictEqual(L.tray.hidden, false);
assert.strictEqual(L.tray.byClass("sg-let").length, 3);
assert.ok(L.tray.byClass("sg-let")[2].classList.contains("late") && !L.tray.byClass("sg-let")[0].classList.contains("late"));
assert.strictEqual(L.tray.byClass("sg-n")[0].textContent, "3");
assert.ok(L.tray.title.includes("answer on: 3") && L.tray.title.includes("too long"), L.tray.title);
// the list opens on a click; "Stop waiting" calls the board and the row goes
L.tray.click();
assert.strictEqual(L.pop.byClass("sg-fu").length, 3);
assert.ok(L.pop.byClass("sg-what").every((n) => n.textContent.length > 0), "every follow-up says what it waits for");
assert.ok(L.pop.textContent.includes("Waiting for a time"), L.pop.textContent);
assert.ok(L.pop.textContent.includes("Waiting for its reply") && L.pop.textContent.includes("Waiting until it is done") && L.pop.textContent.includes("Reminder at"), L.pop.textContent);
L.pop.byClass("sg-no")[1].click();
assert.deepStrictEqual(posts.map((p) => [p.path, p.body]), [["/api/super/loops", {op: "drop", id: "L2"}]]);
posts[0].ok({ok: true});
await settle(); await settle();
assert.strictEqual(L.pop.byClass("sg-fu").length, 2);
assert.strictEqual(L.tray.byClass("sg-n")[0].textContent, "2");
assert.strictEqual(env.refreshes, 1);
// many: 60 loops are drawn up to the book's size and the number says 99+ past 99
L.settle({loops: {open: 120, overdue: 0, items: Array.from({length: 60}, (_, i) => loop("L" + (10 + i), "t" + i, "time", false))}}, {});
assert.strictEqual(L.tray.byClass("sg-let").length, 4);
assert.strictEqual(L.pop.byClass("sg-fu").length, 50);
assert.strictEqual(L.tray.byClass("sg-n")[0].textContent, "99+");
// the lines: three kinds of note, one line each, the task a link, by time; never twice
assert.strictEqual(env.placed.length, 3);
const lines = env.placed.map((p) => p[0].textContent);
assert.ok(lines[0].includes("orders-load has not replied yet. Waited 40 min."), lines[0]);
assert.ok(lines[1].includes("login-fix replied: Fixed, wait for your accept."), lines[1]);
assert.ok(lines[2].includes("beta-build is done.") && !lines[2].includes("undefined"), lines[2]);
assert.ok(env.placed[0][0].title.includes("reminds you again"));
assert.ok(env.placed[1][0].classList.contains("over") && !env.placed[0][0].classList.contains("over"));
env.placed[0][0].byClass("sg-task")[0].click();
assert.deepStrictEqual(env.fronted, ["orders-load"]);
L.settle({loops: {open: 0, overdue: 0, items: []}}, {notes: {items: notes}});
assert.strictEqual(env.placed.length, 3);
// the away block: counts, rows by kind, a close that tells the board
const block = {id: "2026-11-30T07:00:00Z", from: "2026-11-30T07:00:00Z", to: "2026-11-30T10:12:00Z", counts: {delivered: 2, errors: 1, waiting: 0, pressed: 4}, more: 3,
  rows: [{at: "2026-11-30T08:05:00Z", task: "beta-build", kind: "delivered", text: "All checks pass.", src: "d:1"}, {at: "2026-11-30T08:10:00Z", task: "orders-load", kind: "error", text: "", src: "d:2"}, {at: "2026-11-30T09:00:00Z", task: "docs-lint", kind: "pressed", text: "archive", src: "d:3"},
    {at: "2026-11-30T09:10:00Z", task: "cache-warm", kind: "late", text: "40", src: "d:4"}, {at: "2026-11-30T09:20:00Z", task: "old-task", kind: "cleared", text: "person", src: "d:5"}, {at: "2026-11-30T09:21:00Z", task: "gone-task", kind: "cleared", text: "closed", src: "d:6"},
    {at: "2026-11-30T09:30:00Z", task: "invoice-sync", kind: "time", text: "", src: "d:7"}, {at: "2026-11-30T09:40:00Z", task: "login-fix", kind: "delivered", text: "Delivered. Please accept on the board.\nto accept", src: "d:8"}]};
L.settle({away: block}, {});
assert.strictEqual(env.tops.length, 1);
const away = env.tops[0], atext = away.textContent;
for (const part of ["While you were away", "Away 192 min", "2 delivered", "1 with an error", "the board pressed 4 for you", "Delivered", "Error", "Pressed", "All checks pass.", "and 3 more"]) assert.ok(atext.includes(part), part + " in " + atext);
assert.ok(!atext.includes("waiting for you"), atext);  // a zero is left out
// each row says it in words: no bare number, no raw word, no builder talk, one clean sentence for a note with two lines
for (const part of ["Archive", "Waited 40 min for a reply", "Stopped waiting: you dropped it", "Stopped waiting: the task closed", "Reminder", "Delivered. Please accept on the board."]) assert.ok(atext.includes(part), part + " in " + atext);
for (const bad of ["no model call", "written by code", "person", "Please accept on the board. to accept"]) assert.ok(!atext.includes(bad), bad + " in " + atext);
assert.ok(away.byClass("sg-t").some((n) => n.title.includes("to accept")));  // the other line is on hover
L.settle({away: block}, {});
assert.strictEqual(env.tops.length, 1);  // the same block is drawn once
posts.length = 0;
away.byClass("sg-x")[0].click();
assert.deepStrictEqual(posts.map((p) => [p.path, p.body]), [["/api/super/seen", {ack: block.id}]]);
L.settle({away: block}, {});
assert.strictEqual(env.tops.length, 1);  // a block the person closed does not come back
""")

    def test_today_draws_the_counts_the_rows_and_the_diary_and_reads_again_after_an_undo(self) -> None:
        self.run_js(r"""
const undoButtons = [];
const SF = {undoButton: (cid, op, label, tip) => { const b = h("button", {class: "sf-undo", title: tip}, label); undoButtons.push([cid, op]); return b; },
  personAvatar: (c) => h("span", {class: "sa-av me " + (c || ""), title: "You"}), botAvatar: (c) => h("span", {class: "sa-mini sa-bot " + (c || ""), title: "Super agent"}), stampFull: (ms) => "full stamp " + ms};  // the faces and the stamp are superfeed.js's
const D = load("superday.js", "SUPERDAY", SF);
const env = {fronted: [], modes: []};
D.bind({front: (task) => env.fronted.push(task), mode: (on) => env.modes.push(on)});
D.open();
assert.deepStrictEqual(env.modes, [true]);
assert.deepStrictEqual(posts.map((p) => [p.path, p.body]), [["/api/super/day", {}]]);
const answer = {ok: true, day: "2026-11-30", days: ["2026-11-29", "2026-11-30"], counts: {super: 12, you: 5}, more: 2, rows: [
  {at: "2026-11-30T08:52:00Z", by: "super", task: "beta-build", act: "pause", result: "done", cid: "c1", undo: {can: "undo", due: "", via: "resume"}},
  {at: "2026-11-30T09:11:00Z", by: "you", task: "orders-load", act: "guardon", result: "not-applied", why: "The agent host is off."},
  {at: "2026-11-30T09:30:00Z", by: "super", task: "docs-lint", act: "send", result: "failed", cid: "c2", undo: {can: "none", due: "", via: ""}},
  {at: "2026-11-30T10:05:00Z", by: "super", task: "cache-warm", act: "pause", result: "undone", cid: "c3", undo: {can: "redo", due: "", via: "pause"}}],
  diary: ["Today the board pressed 12 for you; you pressed 5.", "Delivered: beta-build."]};
posts[0].ok(answer);
await settle(); await settle();
const text = D.node.textContent;
for (const part of ["12", "5", "times the super agent pressed", "times you pressed", "Today", "Turned the extension check on", "Paused a task", "Sent a message to the agent", "2 earlier rows are not shown", "Diary", "Today the board pressed 12 for you; you pressed 5. Delivered: beta-build."]) assert.ok(text.includes(part), part + " in " + text);
for (const word of ["Not done", "Done", "Failed", "Taken back"]) assert.ok(!text.includes(word), "R3: the result is an icon, not the word " + word);  // 1.9.2 (R3): the words are the icon's hover
assert.ok(!/(^|[^a-z])(You|Super agent)([^a-z]|$)/.test(text.replace("times the super agent pressed", "").replace("times you pressed", "")), "R1: who is a face, not a word");
assert.deepStrictEqual(undoButtons, [["c3", "redo"], ["c1", "undo"]]);  // newest first; a row the board cannot take back has no button
const rows = D.node.byClass("sg-trow");
assert.strictEqual(rows.length, 4);
assert.ok(rows[0].className.includes("undone"));
// who is a face (R1) and how it ended is an icon with its words on hover (R3); the day is a bold word and a date (R4); the time on a row is HH:MM with the full stamp on hover
assert.deepStrictEqual(rows.map((r) => r.byClass("sa-av").length + "/" + r.byClass("sa-bot").length), ["0/1", "0/1", "1/0", "0/1"]);
assert.deepStrictEqual(rows.map((r) => r.byClass("sg-rs")[0].title), ["Taken back", "Failed", "Not done: The agent host is off.", "Done"]);
assert.deepStrictEqual(rows.map((r) => r.byClass("sg-rs")[0].className.replace("sg-rs", "").trim()), ["", "bad", "bad", "good"]);
assert.ok(rows.every((r) => r.byClass("sg-tm")[0].title.startsWith("full stamp ")));
assert.ok(D.node.byClass("sg-dayl")[0].textContent.startsWith("Today"));
assert.ok(rows.every((r) => !r.className.includes("wrap")));
assert.ok(rows[3].title.toLowerCase().includes("pause") && rows[3].title.includes("Done"));  // the reason on hover
assert.ok(!text.toLowerCase().includes("guardon"));  // 1.9.2 (U15): the name of the action is never on the page, its words are
assert.ok(rows[2].title.includes("Turned the extension check on") && rows[2].title.includes("Not done") && rows[2].title.includes("The agent host is off."));  // a row "Not done" carries its reason in the hover
const unknown = load("superday.js", "SUPERDAY", SF);  // an action the board does not know is said as one thing, never by its name
unknown.open();
posts[posts.length - 1].ok({ok: true, day: "2026-11-30", days: ["2026-11-30"], counts: {super: 0, you: 1}, more: 0, rows: [{at: "2026-11-30T09:11:00Z", by: "you", task: "t", act: "some-new-act", result: "done"}], diary: []});
await settle(); await settle();
assert.ok(unknown.node.textContent.includes("Did something the board does not name") && !unknown.node.textContent.includes("some-new-act"));
// the day before: a read of that day, and a way back
const prev = D.node.byClass("sg-nav")[0];
assert.ok(!prev.disabled && D.node.byClass("sg-nav")[1].disabled);
posts.length = 0;
prev.click();
assert.deepStrictEqual(posts.map((p) => p.body), [{day: "2026-11-29"}]);
posts[0].ok({ok: true, day: "2026-11-29", days: ["2026-11-29", "2026-11-30"], counts: {super: 1, you: 0}, more: 0, rows: [], diary: []});
await settle(); await settle();
assert.ok(D.node.textContent.includes("Nothing was pressed on this day."));
assert.ok(!D.node.textContent.includes("Today"));
posts.length = 0;
D.node.byClass("sg-nav")[1].click();
assert.deepStrictEqual(posts.map((p) => p.body), [{}]);  // back to today: no day in the call
// an undo that went through: the day is read again
posts[0].ok(answer);
await settle(); await settle();
posts.length = 0;
D.again();
assert.strictEqual(posts.length, 1);
D.close();
assert.deepStrictEqual(env.modes, [true, false]);
// a day that cannot be read
D.open();
posts[posts.length - 1].no(new Error("down"));
await settle(); await settle();
assert.ok(D.node.textContent.includes("Could not read this day."));
""")


if __name__ == "__main__":
    unittest.main()
