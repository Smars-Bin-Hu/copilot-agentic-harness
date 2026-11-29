"""The views take a task's state from STORE (1.9.x): board.js (List, Lobby, super badge, link mark), super.js, desk.js and live.js.
The page scripts need a whole page, so the pieces that carry the new behaviour are cut out of the source by their marks and run in node with fakes (a fake STORE, fake timers).
Covered only by reading: that draw() paints the List, the Lobby and the badge from the closure variable `rows` (the test shows `rows` is the store's rows when draw runs)."""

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
const assert = require("assert");
let now = 0; const timers = [];
const setTimeout_ = (f, ms) => { const t = {f, at: now + ms, on: true}; timers.push(t); return t; };
const clearTimeout_ = (t) => { if (t) t.on = false; };
const settle = () => new Promise((r) => setImmediate(r));
const advance = async (ms) => { const end = now + ms; for (;;) { await settle(); const next = timers.filter((t) => t.on && t.at <= end).sort((a, b) => a.at - b.at)[0]; if (!next) break; now = next.at; next.on = false; next.f(); } now = end; await settle(); };
// a fake STORE: the test moves rows and link, then calls ping() as the store's frame does
function fakeStore(on, list, extra) {
  const S = {watchers: [], watchCalls: 0, _rows: list || [], _link: "stream", _on: on, _meta: extra || {}};
  S.on = () => S._on; S.rows = () => S._rows.filter((r) => !r.pending); S.meta = () => S._meta; S.link = () => S._link;
  S.get = (name) => S._rows.find((r) => r.name === name) || null;
  S.watch = (fn) => { S.watchCalls++; S.watchers.push(fn); };
  S.start = () => {}; S.onSide = () => {}; S.sideOk = () => false; S.want = () => {}; S.side = () => null;
  S.read = () => ({rev: 0, ver: "", rows: S._rows.filter((r) => !r.pending), shadows: S._rows.filter((r) => r.pending), of: () => [], live: () => [], sig: () => "", making: (list) => list || S._meta.making || []});
  S.ping = () => S.watchers.forEach((fn) => fn(S.rows()));
  return S;
}
globalThis.INTENT = {sigOf: () => "", wrap: (node) => node, badge: () => null, collapse: () => {}, held: () => false};  // intent.js, not under test here
const row = (name, v, more) => Object.assign({name, v, status: "open", state: "quiet"}, more || {});
// a node enough for the link mark
function node(tag) { const n = {tag, hidden: false, title: "", children: [], classes: new Set(), textContent: "",
  classList: {toggle: (c, on) => { on ? n.classes.add(c) : n.classes.delete(c); }, add: (c) => n.classes.add(c)}};
  Object.defineProperty(n, "lastChild", {get: () => n.children[n.children.length - 1]}); return n; }
const h = (tag, attrs, ...kids) => { const n = node(tag); if (attrs && "hidden" in attrs) n.hidden = true; n.children = kids.filter((k) => k && typeof k === "object"); return n; };
const tt = (key) => key;
"""


class ViewTests(unittest.TestCase):
    def run_js(self, body: str) -> None:
        if not NODE:
            self.skipTest("node is not installed")
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "check.js"
            file.write_text(PRELUDE + "\n(async () => {\n" + body + "\n})().then(() => console.log('ok'), (e) => { console.error(e); process.exit(1); });\n", encoding="utf-8")
            done = subprocess.run([NODE, str(file)], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)
        self.assertIn("ok", done.stdout)

    # ---- board.js: the block of the store and the end of the file, with fakes around ----
    def board(self, on: bool, body: str, menu: bool = False) -> None:
        text = source("board.js")
        block = between(text, "  // 1.9.x views: begin", "  // 1.9.x views: end")
        tail = text[text.index("  function refresh(strict)"):text.rindex("})();")]
        code = (
            "let rows = [row('x', 1)], making = [], hidden = 0, asOf = 'then', archiveTo = '', vscode = null, shown = '';\n"
            "let openMenu = null, later = null;\n"
            "const DATA = {serve: {refresh: 3, kb_found: null, space: null}};\n"
            "const drawn = [], applied = [], posts = [], polls = [], onChange = [];\n"
            "const draw = () => drawn.push(rows.map((r) => r.name).join(','));\n"
            "const paintStamp = () => {}, paintSpace = () => {}, paintFound = () => {}, paintElsewhere = () => {};\n"
            + ("const closes = [];\nconst closeMenu = (flush) => { closes.push(flush); openMenu = null; if (flush !== false && later) { const data = later; later = null; apply(data); } };\n" if menu else "const closes = [];\nconst closeMenu = () => {};\n")
            + "const SHELL = {vs() {}}, CHAT = {seen() {}}, superView = null, workbench = null, app = {};\n"
            "const SERVE = {start() {}, post(path) { posts.push(path); return new Promise(() => {}); }, onChange(f) { onChange.push(f); }, busy: () => false};\n"
            "const pollEvery = (s, tick) => polls.push({s, tick});\n"
            "const setTimeout = setTimeout_, clearTimeout = clearTimeout_, t = tt;\n"
            + block + tail + "\nreturn {linkMark, onStore, follow, refresh, getRows: () => rows, drawn, posts, polls, onChange, STORE_: STORE, closes, open: () => { openMenu = {}; }, menuOpen: () => openMenu !== null};\n"
        )
        prefix = "const STORE = fakeStore(" + ("true" if on else "false") + ", [row('a', 1), row('b', 1)], {hidden: 2});\n"
        # the store is a free variable of the page script: give it to the function by name
        self.run_js(prefix + "const make = new Function('STORE', 'row', 'h', 'setTimeout_', 'clearTimeout_', 'tt', " + json.dumps(code) + ");\n"
                    "const page = make(STORE, row, h, setTimeout_, clearTimeout_, tt);\n" + body)

    def test_off_asks_the_board_on_its_timer_and_never_watches(self) -> None:
        self.board(False, r"""
assert.strictEqual(STORE.watchCalls, 0);
assert.strictEqual(page.polls.length, 1);                       // the timer that asks /api/board
page.polls[0].tick();
assert.deepStrictEqual(page.posts, ["/api/board"]);
page.onChange[0]();                                             // a click's refresh asks too
assert.strictEqual(page.posts.length, 2);
assert.strictEqual(page.linkMark.hidden, true);
""")

    def test_on_no_board_request_and_the_rows_come_from_the_store(self) -> None:
        self.board(True, r"""
assert.strictEqual(page.polls.length, 0);                       // no timer
assert.strictEqual(STORE.watchCalls, 1);
await page.refresh(); await page.refresh(true);                 // a click's refresh asks nothing for the rows
page.onChange[0]();
assert.deepStrictEqual(page.posts, []);
STORE._rows = [row("a", 2), row("c", 1), {name: "p", pending: true, state: "sending", cid: "c1"}];
STORE.ping();                                                   // one change: List, Lobby and badge draw from the same `rows`
assert.deepStrictEqual(page.drawn, ["a,c"]);                    // the pending item is left out
assert.deepStrictEqual(page.getRows().map((r) => r.name), ["a", "c"]);
STORE.ping();                                                   // the same again draws nothing
assert.strictEqual(page.drawn.length, 1);
""")

    def test_on_a_click_closes_the_open_menu_and_draws_what_it_held(self) -> None:
        self.board(True, r"""
page.open();                                                    // the person opened a row's menu
STORE._rows = [row("a", 2)]; STORE.ping();                      // a change meanwhile is held, as a poll answer was
assert.deepStrictEqual(page.drawn, []);
await page.refresh(true);                                       // a timer's refresh leaves the menu alone
assert.strictEqual(page.menuOpen(), true);
page.onChange[0]();                                             // the menu item's call is done: the click's refresh closes the menu
assert.strictEqual(page.menuOpen(), false);
assert.deepStrictEqual(page.drawn, ["a"]);                      // and the held rows are drawn (they were stale while the menu stayed)
assert.deepStrictEqual(page.posts, []);                         // still no request for the rows
""", menu=True)

    def test_on_an_answer_in_flight_is_ignored(self) -> None:
        self.board(True, r"""
// a request that was sent before the store took over (the page asks through SERVE directly): its answer does not touch the rows
STORE._rows = [row("n", 5)]; STORE.ping();
assert.deepStrictEqual(page.drawn, ["n"]);
""")
        text = source("board.js")
        self.assertIn("if (stored()) return;  // an answer still in flight", text)

    def test_link_mark_after_ten_seconds_amber_then_red_and_gone_with_the_stream(self) -> None:
        self.board(True, r"""
const mark = page.linkMark;
STORE._link = "poll"; STORE.ping();
await advance(9000); assert.strictEqual(mark.hidden, true);     // not yet
await advance(1500); assert.strictEqual(mark.hidden, false);
assert.strictEqual(mark.children[1].textContent, "board.link.poll"); assert.strictEqual(mark.title, "board.link.poll.tip");
assert.ok(!mark.classes.has("down"));
STORE._link = "down"; STORE.ping();
assert.ok(mark.classes.has("down")); assert.strictEqual(mark.children[1].textContent, "board.link.down");
STORE._link = "stream"; STORE.ping();
assert.strictEqual(mark.hidden, true);
// a short break (under 10 s) shows nothing
STORE._link = "down"; STORE.ping(); await advance(4000); STORE._link = "stream"; STORE.ping(); await advance(20000);
assert.strictEqual(mark.hidden, true);
""")

    def test_the_mark_sits_in_the_status_row_and_has_its_texts(self) -> None:
        text = source("board.js")
        self.assertIn("kbMark, stored() ? linkMark : null", text)
        for lang in ("en", "zh"):
            table = json.loads((WEB.parents[2] / "core" / f"messages.{lang}.json").read_text(encoding="utf-8"))
            for key in ("board.link.poll", "board.link.poll.tip", "board.link.down", "board.link.down.tip"):
                self.assertTrue(table.get(key), (lang, key))

    # ---- super.js ----
    def test_super_asks_its_queue_at_once_when_the_rows_change(self) -> None:
        text = source("super.js")
        block = between(text, "    // 1.9.x: with the store on, a change of the rows", '    addEventListener("resize"')
        for on in ("true", "false"):
            self.run_js("const STORE = fakeStore(" + on + ", [row('a', 1)]);\n"
                        "let polls = 0, scheduled = 0, isLive = true, release = [];\n"
                        "const live = () => isLive, poll = () => { polls++; return new Promise((r) => release.push(r)); }, schedule = () => { scheduled++; }, streamed = () => false, fromStream = () => {};\n"
                        "const document = {hidden: false};\n"
                        "new Function('STORE', 'live', 'poll', 'schedule', 'document', 'row', 'streamed', 'fromStream', " + json.dumps(block) + ")(STORE, live, poll, schedule, document, row, streamed, fromStream);\n"
                        "STORE.ping(); assert.strictEqual(polls, 0);                      // the first picture: nothing to ask\n"
                        + ("STORE._rows = [row('a', 2)]; STORE.ping(); assert.strictEqual(polls, 1);   // a change: asked at once\n"
                           "STORE._rows = [row('a', 3)]; STORE.ping(); assert.strictEqual(polls, 1);   // one in flight: not two at a time\n"
                           "release.shift()(); await settle(); await settle(); assert.strictEqual(polls, 2);  // and once more after it\n"
                           "STORE._rows = [row('a', 3), {name: 'p', pending: true}]; STORE.ping(); await settle(); assert.strictEqual(polls, 2);  // a pending item is not a change\n"
                           if on == "true" else
                           "STORE._rows = [row('a', 2)]; STORE.ping(); assert.strictEqual(polls, 0);   // store off: nothing\n"))

    def test_super_polls_again_at_once_when_the_stream_stops_carrying_the_queue(self) -> None:
        text = source("super.js")
        block = between(text, "    // 1.9.x: with the store on, a change of the rows", '    addEventListener("resize"')
        self.run_js("const STORE = fakeStore(true, [row('a', 1)]);\n"
                    "let polls = 0, carried = true, isLive = true, heard = [];\n"
                    "STORE.onSide = (fn) => heard.push(fn);\n"
                    "const live = () => isLive, poll = () => { polls++; return Promise.resolve(); }, schedule = () => {}, streamed = () => carried, fromStream = () => { polls += 100; };\n"
                    "const document = {hidden: false};\n"
                    "new Function('STORE', 'live', 'poll', 'schedule', 'document', 'row', 'streamed', 'fromStream', " + json.dumps(block) + ")(STORE, live, poll, schedule, document, row, streamed, fromStream);\n"
                    "STORE.ping(); await settle(); assert.strictEqual(polls, 0);                 // carried: no poll\n"
                    "carried = false; STORE.ping(); await settle(); assert.strictEqual(polls, 1);   // the stream stopped: the poll takes over at once\n"
                    "STORE.ping(); await settle(); assert.strictEqual(polls, 1);                  // and it is not asked again for the same drop\n"
                    "carried = true; STORE.ping(); carried = false; STORE.ping(); await settle(); assert.strictEqual(polls, 2);\n"
                    "heard[0]('super'); assert.strictEqual(polls, 102);                           // a line of the topic draws the queue; any other topic does not\n"
                    "heard[0]('live:x'); assert.strictEqual(polls, 102);\n")

    def test_live_follows_the_stream_when_it_carries_the_task_and_asks_when_it_does_not(self) -> None:
        text = source("live.js")
        block = between(text, "  const wanted = () => st.wants.size", "  function kick()")
        self.run_js("const STORE = fakeStore(true, []);\n"
                    "let carried = false, wants = [], posts = 0, seen = false, shown = true;\n"
                    "STORE.sideOk = (topic) => carried && topic === 'live:alpha'; STORE.want = (topic, on) => wants.push(topic + ':' + on);\n"
                    "const st = {task: 'tasks/alpha', sub: '', wants: new Set(['tab']), off: '', busy: false, timer: 0, rev: '', have: -1, fails: 0, hurry: false};\n"
                    "const stale = {hidden: true}, EVERY = 1000, SLOW = 3000, document = {hidden: false}, unseen = () => !shown, onData = () => {};\n"
                    "const SERVE = {post: () => { posts++; return Promise.resolve({live: {}}); }};\n"
                    "const timers = [], setTimeout = (f, ms) => { timers.push([f, ms]); return timers.length; };\n"
                    "const api = new Function('STORE', 'st', 'stale', 'EVERY', 'SLOW', 'document', 'unseen', 'onData', 'SERVE', 'setTimeout', " + json.dumps(block + "\nreturn {loop, syncWant, streamed, topicOf};") + ")(STORE, st, stale, EVERY, SLOW, document, unseen, onData, SERVE, setTimeout);\n"
                    "api.loop(); await settle(); assert.strictEqual(posts, 1);                      // not carried: the question\n"
                    "assert.deepStrictEqual(wants, ['live:alpha:true']);                         // and the stream is asked for, by the task's name\n"
                    "carried = true; timers.length = 0; api.loop(); await settle(); assert.strictEqual(posts, 1);   // carried: no question\n"
                    "assert.deepStrictEqual(timers.map((t) => t[1]), [1000]);                    // only a look again whether it still does\n"
                    "carried = false; timers.length = 0; api.loop(); await settle(); assert.strictEqual(posts, 2);   // it stopped: the question again\n"
                    "shown = false; api.syncWant(); assert.deepStrictEqual(wants, ['live:alpha:true', 'live:alpha:false']);   // a frame nobody sees lets go of the topic\n"
                    "shown = true; st.task = 'tasks/beta'; api.syncWant(); assert.deepStrictEqual(wants.slice(2), ['live:beta:true']);\n"
                    "st.wants.clear(); api.syncWant(); assert.strictEqual(wants[wants.length - 1], 'live:beta:false');\n")

    # ---- desk.js ----
    def test_desk_header_state_before_the_pull_and_pull_at_once(self) -> None:
        text = source("desk.js")
        head = between(text, "  // 1.9.x views: begin", "  // 1.9.x views: end")
        watch = between(text, "    if (STORE.on()) {  // 1.9.x", "    poller = pollEvery(DATA.serve.refresh")
        for on in ("true", "false"):
            self.run_js("const STORE = fakeStore(" + on + ", [row('t1', 1, {state: 'quiet'})]);\n"
                        "const sets = [], pulls = []; let busy = false, typingNow = false;\n"
                        "const desk = {name: 't1', state: 'quiet', status: 'open'}, ui = {state: {set: (key, fn) => sets.push(fn())}};\n"
                        "const served = () => true, stateTag = (r) => ({className: 'tag', textContent: r.state, title: ''});\n"
                        "let hiddenNow = false;\n"
                        "const SERVE = {busy: () => busy}, typing = () => typingNow, pull = () => { pulls.push(sets.length); return Promise.resolve(); }, pullIfSeen = () => (hiddenNow ? null : pull());  // desk.js: nothing is asked while nobody looks\n"
                        "const run = new Function('STORE', 'desk', 'ui', 'served', 'stateTag', 'SERVE', 'typing', 'pull', 'pullIfSeen', 'row', " + json.dumps(head + "\n" + watch) + ");\n"
                        "run(STORE, desk, ui, served, stateTag, SERVE, typing, pull, pullIfSeen, row);\n"
                        + ("STORE.ping(); assert.strictEqual(pulls.length, 0);                    // same v: nothing\n"
                           "STORE._rows = [row('t1', 2, {state: 'working'})]; STORE.ping();\n"
                           "assert.strictEqual(sets.length, 1); assert.strictEqual(sets[0].textContent, 'working');  // the header first\n"
                           "assert.deepStrictEqual(pulls, [1]);                                       // then the pull, at once\n"
                           "STORE._rows = [row('other', 9)]; STORE.ping(); assert.strictEqual(pulls.length, 1);   // another task: nothing\n"
                           "STORE._rows = [row('t1', 3, {state: 'waiting'})]; busy = true; STORE.ping();\n"
                           "assert.strictEqual(sets.length, 2); assert.strictEqual(pulls.length, 1);  // a click is busy: the header, no pull (the timer comes)\n"
                           if on == "true" else
                           "STORE._rows = [row('t1', 2)]; STORE.ping(); assert.strictEqual(sets.length, 0); assert.strictEqual(pulls.length, 0); assert.strictEqual(STORE.watchCalls, 0);\n"))

    def test_desk_asks_for_its_parts_only_when_the_task_topic_says_so(self) -> None:
        text = source("desk.js")
        block = between(text, "    // 1.9.x told (parts.js", "  }\n})();").replace("poller = pollEvery", "const poller = pollEvery")
        head = "let owed = false, wake = false, pulledAt = 0, late = null;\n"
        tail = "\nreturn {owed: () => owed, wake: (value) => { wake = value; }, pulled: () => { pulledAt = Date.now(); }};"
        names = "STORE, loader, DATA, document, unseen, SERVE, typing, nobodyLooks, desk, startingNow, STARTING_PULL, pull, pullIfSeen, pollEvery, setInterval, setTimeout, clearTimeout, Date"
        code = (
            "const lines = [], wants = [], calls = [], ticks = []; let ok = true, busy = false, looks = true, starting = false;\n"
            "const STORE = {on: () => true, sideOk: () => ok, want: (topic, on) => wants.push([topic, on]), onSide: (fn) => lines.push(fn), watch: () => {}, get: () => ({v: 1})};\n"
            "const loader = {told: (kind) => calls.push('told:' + kind)};\n"
            "const DATA = {desk: {name: 't1'}, serve: {refresh: 3}}, document = {hidden: false, addEventListener: () => {}};\n"
            "const desk = {starting: {since: '1970-01-01T00:00:00Z'}};\n"
            "let api = null; const pull = () => { calls.push('pull'); if (api) api.pulled(); return Promise.resolve(); };\n"
            "const pollEvery = (seconds, tick) => { ticks.push(tick); return {stopped: () => false}; }, setInterval = (fn) => { ticks.push(fn); };\n"
            "const run = new Function(" + json.dumps(names) + ", " + json.dumps(head + block + tail) + ");\n"
            "const fakeDate = {now: () => now, parse: Date.parse}; api = run(STORE, loader, DATA, document, () => false, {busy: () => busy}, () => false, () => !looks, desk, () => starting, 1500, pull, () => (looks ? pull() : null), pollEvery, setInterval, setTimeout_, clearTimeout_, fakeDate);\n"
            "const line = (more) => Object.assign({t: 'ev', topic: 'task:t1', epoch: 'e', mark: 5, any: 2, v: 3, stream: [1, 10], link: 'l'}, more || {});\n"
            "const feed = (l) => lines.forEach((fn) => fn('task:t1', null, l));\n"
            "assert.deepStrictEqual(wants, [['task:t1', true]]);\n"
            "feed(line()); await advance(1100); assert.deepStrictEqual(calls.splice(0), ['told:all', 'pull']);            // the first line: one look\n"
            "feed(line()); await advance(5000); assert.deepStrictEqual(calls, []);                                          // the same: nothing\n"
            "feed(line({mark: 6, any: 3})); await advance(5000); assert.deepStrictEqual(calls, []);                         // a change nobody could name: nothing\n"
            "feed(line({mark: 7, any: 3})); await advance(50); assert.deepStrictEqual(calls.splice(0), ['pull']);           // the task's own mark: the core and the open tab, at once when it is long since the last\\n"
            "feed(line({mark: 8, any: 3})); await advance(1000); assert.deepStrictEqual(calls, []); await advance(2100); assert.deepStrictEqual(calls.splice(0), ['pull']);   // ... and then at the pace of the poll\\n"
            "feed(line({mark: 7, any: 3, stream: [2, 30]})); await advance(3100); assert.deepStrictEqual(calls.splice(0), ['told:stream']);   // only the chat's file: the parts that read it\n"
            "feed(line({mark: 7, any: 3, stream: [2, 30], v: 4})); await advance(1100); assert.deepStrictEqual(calls.splice(0), ['told:all', 'pull']);   // the row moved: everything\n"
            "busy = true; feed(line({mark: 7, any: 3, stream: [2, 30], v: 5})); await advance(1100); assert.deepStrictEqual(calls, []); assert.strictEqual(api.owed(), true); busy = false;   // put off: owed\n"
            "const tick = ticks[0]; assert.ok(tick() !== null); assert.deepStrictEqual(calls.splice(0), ['pull']); assert.strictEqual(api.owed(), false);   // the timer asks what is owed\n"
            "assert.strictEqual(tick(), null); assert.deepStrictEqual(calls, []);                                           // told: the timer asks nothing\n"
            "ok = false; assert.ok(tick() !== null); assert.deepStrictEqual(calls.splice(0), ['pull']);                      // the stream is down: it asks as before\n"
            "ok = true; api.wake(true); assert.ok(tick() !== null); calls.splice(0); assert.strictEqual(tick(), null);       // shown again: one ask\n"
            "const startTick = ticks[1]; starting = true; ok = false; startTick(); assert.deepStrictEqual(calls.splice(0), ['pull']);   // no stream: the card of the start follows closely\n"
            "ok = true; await advance(130000); calls.splice(0); startTick(); assert.deepStrictEqual(calls.splice(0), ['pull']);                                       // told: one look after START_LATE (the card began in 1970), none again for the same start\n"
            "startTick(); assert.deepStrictEqual(calls, []);\n")
        self.run_js(code)

    # ---- live.js ----
    def test_live_asks_at_once_when_the_row_of_its_task_changes(self) -> None:
        text = source("live.js")
        block = between(text, "  // 1.9.x: with the store on, a change of this task's row", "  // --- B19")
        self.run_js("const STORE = fakeStore(true, [row('t1', 1)]);\n"
                    "const st = {task: 'tasks/t1', timer: {on: true}, busy: false, hurry: false}; let loops = 0;\n"
                    "const wanted = () => true, unseen = () => false, document = {hidden: false}, loop = () => { loops++; st.timer = 0; };\n"
                    "const clearTimeout = clearTimeout_;\n"
                    "new Function('STORE', 'st', 'wanted', 'unseen', 'document', 'loop', 'clearTimeout', " + json.dumps(block) + ")(STORE, st, wanted, unseen, document, loop, clearTimeout);\n"
                    "STORE.ping(); assert.strictEqual(loops, 0);                                // first sight\n"
                    "STORE._rows = [row('t1', 2)]; STORE.ping(); assert.strictEqual(loops, 1);   // changed: asked now\n"
                    "STORE.ping(); assert.strictEqual(loops, 1);                                // same v\n"
                    "STORE._rows = [row('t1', 3)]; st.busy = true; STORE.ping(); assert.strictEqual(loops, 1); assert.strictEqual(st.hurry, true);  // in flight: right after it\n"
                    "STORE._rows = [row('t1', 4)]; st.busy = false; STORE._on = false; STORE.ping(); assert.strictEqual(loops, 1);  // store off: nothing\n")


if __name__ == "__main__":
    unittest.main()
