"""store.js and actions.js (1.9.x): the page's one state, the numbered lines that move it, pending items, and the iframe way.
They run in node with a fake SERVE.wire whose answer is a stream the test feeds line by line, and a fake clock."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import support  # noqa: F401 - the engine on sys.path

WEB = Path(__file__).resolve().parents[1] / "engine" / "modules" / "task" / "web"
NODE = shutil.which("node")

PRELUDE = r"""
const assert = require("assert"), fs = require("fs");
const code = ["store.js", "actions.js"].map((name) => fs.readFileSync(process.argv[2] + "/" + name, "utf8")).join("\n");
let now = 0; const timers = [];
const fakeSet = (f, ms) => { const t = {f, at: now + ms, on: true}; timers.push(t); return t; };
const fakeClear = (t) => { if (t) t.on = false; };
const fakeEvery = (f, ms) => { const t = {f: () => { t.on = true; t.at = now + ms; f(); }, at: now + ms, on: true, every: true}; timers.push(t); return t; };
const advance = async (ms) => { const end = now + ms; for (;;) { await settle(); const next = timers.filter((t) => t.on && t.at <= end).sort((a, b) => a.at - b.at)[0]; if (!next) break; now = next.at; next.on = false; next.f(); } now = end; await settle(); };
const settle = () => new Promise((r) => setImmediate(r));
let frames = [];
const frame = async () => { await settle(); const q = frames.splice(0); q.forEach((f) => f()); };
const enc = new TextEncoder();
let calls = [], posts = [], listeners = [], sent = [];
// a call of SERVE.wire waits until the test answers it
const SERVE = {
  wire: (path, body, signal) => new Promise((res, rej) => calls.push({path, body, signal, res, rej})),
  post: (path, body) => new Promise((res, rej) => posts.push({path, body, ok: res, no: (message, data) => rej(Object.assign(new Error(message), {data}))})),
};
// answers a call with a stream: feed(object) sends one line, end() ends it
function stream(call, ok = true) {
  const waits = []; const chunks = []; let ended = false;
  const reader = {read: () => new Promise((res) => { if (chunks.length) res({done: false, value: chunks.shift()}); else if (ended) res({done: true}); else waits.push(res); }), cancel() {}};
  const push = (chunk) => { if (waits.length) waits.shift()({done: false, value: chunk}); else chunks.push(chunk); };
  call.res({ok, body: {getReader: () => reader}});
  return {feed: (obj) => push(enc.encode(JSON.stringify(obj) + "\n")), raw: (text) => push(enc.encode(text)), end: () => { ended = true; while (waits.length) waits.shift()({done: true}); }};
}
const answer = (call, data, ok = true) => call.res({ok, json: () => Promise.resolve(data)});
function boot(data, framed) {
  const win = {}; const par = framed ? {postMessage: (msg, origin) => sent.push({msg, origin})} : win; win.parent = par;
  const make = new Function("DATA", "SERVE", "window", "location", "setTimeout", "clearTimeout", "setInterval", "requestAnimationFrame", "addEventListener", "console",
    code + "\nreturn {STORE, ACTIONS};");
  const api = make(data, SERVE, win, {origin: "http://board"}, fakeSet, fakeClear, fakeEvery, (f) => frames.push(f), (type, fn) => listeners.push({type, fn}), {error(e) { throw e; }});
  api.STORE.start(data); api.parent = par;
  return api;
}
const post = (fn, data, source) => listeners.filter((l) => l.type === "message").forEach((l) => l.fn({data, origin: "http://board", source}));
const row = (name, v, more) => Object.assign({name, v, status: "open"}, more || {});
const E = {core: "hub", epoch: "e1", seq: 7, rows: [row("a", 1), row("b", 1)]};
const names = (api) => api.STORE.rows().map((r) => r.name).join(",");
const lastCall = (path) => calls.filter((c) => c.path === path).pop();
// every request of the stream names the page and says whether it is in front (the board's timers run only while a page looks)
const asked = (call, body) => { assert.ok(typeof call.body.page === "string" && call.body.page.length >= 6, "no page name"); assert.ok(Number.isInteger(call.body.n) && call.body.n > 0, "no number"); return Object.assign({}, body, {page: call.body.page, visible: true, n: call.body.n}); };
"""


class StoreTests(unittest.TestCase):
    def run_js(self, body: str) -> None:
        if not NODE:
            self.skipTest("node is not installed")
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "check.js"
            file.write_text(PRELUDE + "\n(async () => {\n" + body + "\n})().then(() => console.log('ok'), (e) => { console.error(e); process.exit(1); });\n", encoding="utf-8")
            done = subprocess.run([NODE, str(file), str(WEB)], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)
        self.assertIn("ok", done.stdout)

    def test_the_page_says_whether_it_is_in_front_and_tells_the_board_when_that_changes(self) -> None:
        self.run_js(r"""
const docs = [];
globalThis.document = {visibilityState: "hidden", addEventListener: (type, fn) => docs.push({type, fn})};
const fire = () => docs.filter((d) => d.type === "visibilitychange").forEach((d) => d.fn());
calls = []; posts = [];
const api = boot(E);
assert.strictEqual(calls[0].path, "/api/stream"); assert.strictEqual(calls[0].body.visible, false);   // opened in a background tab
const page = calls[0].body.page; assert.ok(page.length >= 6);
document.visibilityState = "visible"; fire();
let look = lastCall("/api/look"); assert.deepStrictEqual(look.body, {page, visible: true, n: look.body.n}); assert.ok(look.body.n > calls[0].body.n);   // the person came back: the board builds once; every word has a higher number
look.res({ok: true, json: () => Promise.resolve({ok: true})});
document.visibilityState = "hidden"; fire();
assert.strictEqual(calls.filter((c) => c.path === "/api/look").length, 2); assert.deepStrictEqual(lastCall("/api/look").body, {page, visible: false, n: look.body.n + 1});
lastCall("/api/look").rej(new Error("down")); await advance(10);   // a failed look is one lost word: nothing breaks, the next change says it again
document.visibilityState = "visible"; fire();
assert.strictEqual(calls.filter((c) => c.path === "/api/look").length, 3);
await advance(40000);   // the stream goes silent: the poll carries the same page and word
const poll = lastCall("/api/state"); assert.deepStrictEqual([poll.body.page, poll.body.visible], [page, true]);
// a page in a frame does not own a stream: it says nothing
docs.length = 0; calls = [];
boot(E, true);
fire(); document.visibilityState = "hidden"; fire(); await advance(6000);
assert.strictEqual(calls.length, 0);   // nothing asked or told, in front or not (actions.js listens too: only to time its waits)
delete globalThis.document;
""")

    def test_a_page_in_the_background_gives_its_stream_back_and_takes_it_again_from_its_number(self) -> None:
        self.run_js(r"""
const docs = [];
globalThis.document = {visibilityState: "visible", addEventListener: (type, fn) => docs.push({type, fn})};
const fire = () => docs.filter((d) => d.type === "visibilitychange").forEach((d) => d.fn());
calls = []; posts = [];
const api = boot(E), S = api.STORE;
const s = stream(calls[0]); s.feed({t: "hello", epoch: "e1", seq: 7, snap: {}}); await settle();
assert.strictEqual(S.link(), "stream");
const streams = () => calls.filter((c) => c.path === "/api/stream").length, polls = () => calls.filter((c) => c.path === "/api/state").length;
document.visibilityState = "hidden"; fire();
await advance(4000); assert.strictEqual(S.link(), "stream");                       // a short look away keeps it
document.visibilityState = "visible"; fire(); await advance(10);
assert.strictEqual(streams(), 1);
document.visibilityState = "hidden"; fire();
await advance(5100); assert.strictEqual(S.link(), "down");                         // five seconds in the background: given back
await advance(180000); assert.strictEqual(streams(), 1); assert.strictEqual(polls(), 0);   // no retry, no long poll while hidden
document.visibilityState = "visible"; fire(); await advance(10);
assert.strictEqual(streams(), 2);
const again = lastCall("/api/stream"); assert.deepStrictEqual([again.body.since, again.body.epoch, again.body.visible], [7, "e1", true]);   // from the number it holds: the events of meanwhile come
delete globalThis.document;
""")

    def test_the_page_reports_long_tasks_and_late_lines_on_requests_it_makes_anyway(self) -> None:
        self.run_js(r"""
const docs = [], watchers = [];
globalThis.document = {visibilityState: "visible", addEventListener: (type, fn) => docs.push({type, fn})};
globalThis.PerformanceObserver = function (fn) { watchers.push(fn); this.observe = () => {}; };
globalThis.PerformanceObserver.supportedEntryTypes = ["longtask"];
const longtask = (ms) => watchers.forEach((fn) => fn({getEntries: () => [{duration: ms}]}));
calls = []; posts = [];
boot(Object.assign({}, E, {epoch: "off"}));   // the board's meter is off: the page watches nothing and starts no timer
assert.strictEqual(watchers.length, 0); assert.strictEqual(timers.filter((t) => t.every).length, 0);
calls = [];
const api = boot(Object.assign({}, E, {meter: true}));
assert.strictEqual(calls[0].body.pg, undefined);   // nothing to say yet: the body is what it was
const feed = stream(calls[0]);
feed.feed({t: "hello", epoch: "e1", seq: 7, snap: {}});
await advance(5);
longtask(80); longtask(200);
// the first line of a connection is the baseline: it is never late; one that came 300 ms later than its best is
const here = performance.now();
feed.feed({t: "ev", seq: 8, topic: "rows", put: {}, ts: here - 50});       // age 50 ms (plus whatever the clocks differ by)
await advance(5);
feed.feed({t: "ev", seq: 9, topic: "rows", put: {}, ts: performance.now() - 350});   // age 350 ms: 300 later than the best
await advance(5);
now += 31000; await advance(0);                                              // the 30 s report: it is visible and has something to say
const look = lastCall("/api/look");
assert.ok(look, "no report");
const pg = look.body.pg;
assert.strictEqual(pg.lt, 2); assert.strictEqual(pg.ltsum, 280); assert.strictEqual(pg.ltmax, 200);
assert.strictEqual(pg.lag, 2); assert.ok(pg.lagmax >= 250 && pg.lagmax <= 400, JSON.stringify(pg));
assert.deepStrictEqual(Object.keys(look.body).sort(), ["n", "page", "pg", "visible"]);
look.res({ok: true, json: () => Promise.resolve({ok: true})});
await advance(31000);
assert.strictEqual(calls.filter((c) => c.path === "/api/look").length, 1);   // nothing new: no second report
longtask(60);
document.visibilityState = "hidden"; docs.filter((d) => d.type === "visibilitychange").forEach((d) => d.fn());
assert.strictEqual(lastCall("/api/look").body.pg.lt, 1);                      // the visibility change carries what there is
assert.strictEqual(lastCall("/api/look").body.visible, false);
delete globalThis.document; delete globalThis.PerformanceObserver;
""")

    def test_without_core_nothing_is_asked_and_the_store_is_off(self) -> None:
        self.run_js(r"""
for (const data of [{}, {core: "classic", rows: [row("a", 1)], epoch: "e", seq: 1}]) {
  calls = []; posts = [];
  const api = boot(data);
  assert.strictEqual(api.STORE.on(), false); assert.strictEqual(calls.length, 0); assert.deepStrictEqual(api.STORE.rows(), []);
  assert.strictEqual(api.STORE.link(), "down");
  api.STORE.pend({cid: "c-1", name: "x"}); assert.deepStrictEqual(api.STORE.rows(), []);   // nothing pends in a page without a core
  api.ACTIONS.run({path: "/api/create", body: {title: "t"}, pending: {name: "t"}});         // it just posts, as before: no cid, no pending item
  assert.deepStrictEqual(posts[0].body, {title: "t"}); assert.deepStrictEqual(api.STORE.rows(), []);
  await advance(120000); assert.strictEqual(calls.length, 0);
}
""")

    def test_rows_come_at_once_from_the_embedded_data_and_the_stream_starts_from_its_numbers(self) -> None:
        self.run_js(r"""
const api = boot(E);
assert.strictEqual(api.STORE.on(), true); assert.strictEqual(names(api), "a,b"); assert.strictEqual(api.STORE.get("b").v, 1);
assert.strictEqual(calls.length, 1); assert.strictEqual(calls[0].path, "/api/stream");
assert.deepStrictEqual(calls[0].body, asked(calls[0], {topics: ["rows", "acts"], since: 7, epoch: "e1"}));
assert.strictEqual(api.STORE.link(), "down");                                              // not yet: a stream is not there until it said hello
const s = stream(calls[0]); s.feed({t: "hello", epoch: "e1", seq: 7}); await settle();
assert.strictEqual(api.STORE.link(), "stream");
""")

    def test_an_event_with_the_next_seq_changes_the_rows_and_the_watchers_hear_once_per_frame(self) -> None:
        self.run_js(r"""
const api = boot(E); let heard = [];
api.STORE.watch((rows) => heard.push(rows.map((r) => r.name + r.v).join(",")));
const s = stream(calls[0]); s.feed({t: "hello", epoch: "e1", seq: 7});
s.feed({t: "ev", seq: 8, topic: "rows", put: {a: row("a", 2)}});
s.feed({t: "ev", seq: 9, topic: "rows", put: {c: row("c", 1)}, order: ["c", "a", "b"]});
s.feed({t: "ev", seq: 10, topic: "rows", del: ["b"]});
await settle(); await frame();
assert.deepStrictEqual(heard, ["c1,a2"]);                                                  // three events, one frame, one call
assert.strictEqual(api.STORE.seq(), 10);
s.feed({t: "beat", seq: 10}); await settle(); await frame(); assert.strictEqual(heard.length, 1);
""")

    def test_an_event_carries_making_and_hidden_in_extra_and_the_views_read_them_at_the_top(self) -> None:
        self.run_js(r"""
const api = boot(Object.assign({}, E, {hidden: 2, making: [{name: "old", cid: "c-1"}]}));
const s = stream(calls[0]); s.feed({t: "hello", epoch: "e1", seq: 7});
await settle(); await frame();
assert.deepStrictEqual(api.STORE.meta().making.map((m) => m.name), ["old"]);
s.feed({t: "ev", seq: 8, topic: "rows", extra: {making: [{name: "new", cid: "c-2"}], hidden: 3, space: {mb: 5}}});  // nothing but extra: a task being made in another tab
await settle(); await frame();
assert.deepStrictEqual(api.STORE.meta().making.map((m) => m.name), ["new"]);
assert.strictEqual(api.STORE.meta().hidden, 3);
assert.deepStrictEqual(api.STORE.meta().extra.space, {mb: 5});
s.feed({t: "ev", seq: 9, topic: "rows", extra: {making: [], hidden: null}});                                       // made: the entry goes; a key that is gone comes as null
await settle(); await frame();
assert.deepStrictEqual(api.STORE.meta().making, []);
assert.strictEqual(api.STORE.meta().hidden, 0);
""")

    def test_an_older_seq_is_dropped_and_a_gap_connects_again_with_the_seq_held(self) -> None:
        self.run_js(r"""
const api = boot(E); let n = 0; api.STORE.watch(() => n++);
const s = stream(calls[0]); s.feed({t: "hello", epoch: "e1", seq: 7});
s.feed({t: "ev", seq: 8, topic: "rows", put: {a: row("a", 2)}});
s.feed({t: "ev", seq: 8, topic: "rows", put: {a: row("a", 99)}});                          // the same number again
s.feed({t: "ev", seq: 3, topic: "rows", put: {a: row("a", 98)}});                          // an old one
await settle();
assert.strictEqual(api.STORE.get("a").v, 2); assert.strictEqual(calls.length, 1);
s.feed({t: "ev", seq: 11, topic: "rows", put: {a: row("a", 5)}});                           // 9 and 10 are missing
await settle();
assert.strictEqual(api.STORE.get("a").v, 2);
assert.strictEqual(calls.length, 2); assert.strictEqual(calls[1].path, "/api/stream");
assert.deepStrictEqual(calls[1].body, asked(calls[1], {topics: ["rows", "acts"], since: 8, epoch: "e1"}));
""")

    def test_another_epoch_or_resync_starts_from_zero(self) -> None:
        self.run_js(r"""
const api = boot(E);
let s = stream(calls[0]); s.feed({t: "hello", epoch: "e2", seq: 3});                         // another board process, and no snapshot with it
await settle();
assert.strictEqual(calls.length, 2); assert.deepStrictEqual(calls[1].body, asked(calls[1], {topics: ["rows", "acts"], since: 0, epoch: ""}));
s = stream(calls[1]); s.feed({t: "hello", epoch: "e2", seq: 3, snap: {rows: {z: row("z", 1)}, order: ["z"]}});
await settle(); assert.strictEqual(names(api), "z"); assert.strictEqual(api.STORE.epoch(), "e2"); assert.strictEqual(api.STORE.seq(), 3);
s.feed({t: "resync"}); await settle();
assert.strictEqual(calls.length, 3); assert.deepStrictEqual(calls[2].body, asked(calls[2], {topics: ["rows", "acts"], since: 0, epoch: ""}));
""")

    def test_a_stream_silent_for_30_s_changes_to_the_long_poll_and_is_tried_again_after_60_s(self) -> None:
        self.run_js(r"""
const api = boot(E);
let s = stream(calls[0]); s.feed({t: "hello", epoch: "e1", seq: 7}); await settle();
await advance(29000); assert.strictEqual(api.STORE.link(), "stream");
s.feed({t: "beat", seq: 7}); await advance(29000); assert.strictEqual(api.STORE.link(), "stream");   // a line starts the 30 s again
await advance(2000);
assert.strictEqual(api.STORE.link(), "poll");
const poll = lastCall("/api/state"); assert.ok(poll);
assert.deepStrictEqual(poll.body, asked(poll, {topics: ["rows", "acts"], since: 7, epoch: "e1", wait: 20}));
answer(poll, {epoch: "e1", seq: 8, events: [{seq: 8, topic: "rows", put: {a: row("a", 4)}}]}); await settle();
assert.strictEqual(api.STORE.get("a").v, 4); assert.strictEqual(api.STORE.link(), "poll");
const again = lastCall("/api/state"); assert.notStrictEqual(again, poll); assert.strictEqual(again.body.since, 8);   // asks again with what it holds
const before = calls.filter((c) => c.path === "/api/stream").length;
await advance(60000);
assert.strictEqual(calls.filter((c) => c.path === "/api/stream").length, before + 1);
s = stream(lastCall("/api/stream")); s.feed({t: "hello", epoch: "e1", seq: 8}); await settle();
assert.strictEqual(api.STORE.link(), "stream");                                            // taken back
const stray = calls.filter((c) => c.path === "/api/state").length;
answer(lastCall("/api/state"), {epoch: "e1", seq: 9, events: [{seq: 9, topic: "rows", put: {a: row("a", 9)}}]}); await settle();
assert.strictEqual(api.STORE.get("a").v, 4);                                               // a late answer of the poll is not used any more
assert.strictEqual(calls.filter((c) => c.path === "/api/state").length, stray);
""")

    def test_a_stream_that_cannot_open_or_breaks_uses_the_poll_and_a_poll_that_fails_says_down(self) -> None:
        self.run_js(r"""
const api = boot(E);
calls[0].rej(new Error("offline")); await settle();
assert.strictEqual(api.STORE.link(), "poll");
lastCall("/api/state").rej(new Error("offline")); await settle();
assert.strictEqual(api.STORE.link(), "down");
await advance(5000); assert.strictEqual(lastCall("/api/state").body.wait, 20);
answer(lastCall("/api/state"), {epoch: "e1", seq: 7, events: []}); await settle();
assert.strictEqual(api.STORE.link(), "poll");
// a snapshot older than what is held does not go over it
answer(lastCall("/api/state"), {epoch: "e1", seq: 2, snap: {rows: {q: row("q", 1)}, order: ["q"]}}); await settle();
assert.strictEqual(names(api), "a,b");
""")

    def test_a_pending_item_is_in_the_rows_fails_with_its_reason_and_goes_when_the_real_row_comes(self) -> None:
        self.run_js(r"""
const api = boot(E); let n = 0; api.STORE.watch(() => n++);
const s = stream(calls[0]); s.feed({t: "hello", epoch: "e1", seq: 7});
api.STORE.pend({cid: "c-1", name: "new one"});
let shadows = api.STORE.read().shadows;
assert.strictEqual(api.STORE.rows().length, 2);   // an intent is no row: only the reader (read) has it, as a shadow
assert.strictEqual(shadows.length, 1); assert.strictEqual(shadows[0].pending, true); assert.strictEqual(shadows[0].state, "sending");
assert.strictEqual(api.STORE.get("new one"), null);
api.STORE.fail("c-1", "no room"); shadows = api.STORE.read().shadows;
assert.strictEqual(shadows[0].state, "failed"); assert.strictEqual(shadows[0].why, "no room");
await frame(); assert.strictEqual(n, 1);
s.feed({t: "ev", seq: 8, topic: "rows", put: {"new one": row("new one", 1, {cid: "c-1"})}}); await settle();
assert.strictEqual(api.STORE.rows().length, 3); assert.strictEqual(api.STORE.read().shadows.length, 0);   // the real row took its place
api.STORE.pend({cid: "c-2", name: "x"}); api.STORE.drop("c-2"); assert.strictEqual(api.STORE.read().shadows.length, 0);
// another epoch keeps the pending item and marks it unsure
api.STORE.pend({cid: "c-3", name: "y"});
s.feed({t: "resync"}); await settle();
const s2 = stream(calls[1]); s2.feed({t: "hello", epoch: "e9", seq: 1, snap: {rows: {}, order: []}}); await settle();
assert.strictEqual(api.STORE.rows().length, 0); assert.strictEqual(api.STORE.read().shadows.length, 1); assert.strictEqual(api.STORE.read().shadows[0].uncertain, true);
""")

    def test_actions_run_puts_a_cid_in_the_body_and_fails_the_pending_item_on_an_error_answer(self) -> None:
        self.run_js(r"""
const api = boot(E);
const done = api.ACTIONS.run({path: "/api/create", body: {title: "t"}, pending: {name: "t"}});
const p = posts[0]; assert.ok(/^c-[0-9a-f]{16}$/.test(p.body.cid)); assert.strictEqual(p.body.title, "t");
let item = api.STORE.read().shadows[0]; assert.strictEqual(item.cid, p.body.cid); assert.strictEqual(item.state, "sending");
p.no("the folder is full", {fallback: "copy me"});
await assert.rejects(done, /the folder is full/);
item = api.STORE.read().shadows[0]; assert.strictEqual(item.state, "failed"); assert.strictEqual(item.why, "the folder is full"); assert.strictEqual(item.fallback, "copy me");
// an answer that works leaves the item for the real row
const ok = api.ACTIONS.run({path: "/api/send", body: {m: 1}, pending: {name: "m"}}); posts[1].ok({accepted: true});
assert.deepStrictEqual(await ok, {accepted: true}); assert.strictEqual(api.STORE.read().shadows.length, 2);
// an acts event
api.ACTIONS.run({path: "/api/send", body: {m: 2}, pending: {name: "n"}});
const cid = posts[2].body.cid, s = stream(calls[0]); s.feed({t: "hello", epoch: "e1", seq: 7});
s.feed({t: "ev", seq: 8, topic: "acts", cid, state: "done"}); await settle();
assert.strictEqual(api.STORE.read().shadows.find((r) => r.cid === cid).state, "sending");
s.feed({t: "ev", seq: 9, topic: "acts", cid, state: "failed", why: "refused", fallback: "text"}); await settle();
const bad = api.STORE.read().shadows.find((r) => r.cid === cid); assert.strictEqual(bad.state, "failed"); assert.strictEqual(bad.why, "refused"); assert.strictEqual(bad.fallback, "text");
""")

    def test_a_mark_is_no_row_and_goes_with_the_row_that_names_its_cid_or_on_a_failure(self) -> None:
        self.run_js(r"""
const api = boot(E);
const s = stream(calls[0]); s.feed({t: "hello", epoch: "e1", seq: 7}); await settle();
const done = api.ACTIONS.call("/api/act", {task: "a", code: "X1"}, {act: "approve", key: "X1"});
const p = posts[0]; assert.strictEqual(p.body.task, "a"); assert.ok(/^c-[0-9a-f]{16}$/.test(p.body.cid));
assert.strictEqual(api.STORE.rows().length, 2);                                   // a mark is no row: no list or lobby draws it
assert.strictEqual(api.STORE.get("a").name, "a"); assert.strictEqual(api.STORE.marks("a").length, 1); assert.strictEqual(api.STORE.marks("b").length, 0);
assert.ok(api.ACTIONS.marked("a", "approve", "X1")); assert.ok(!api.ACTIONS.marked("a", "approve", "X2")); assert.ok(!api.ACTIONS.marked("a", "stop"));
p.ok({accepted: true, cid: p.body.cid});                                          // accepted: nothing is told yet, the promise waits for the server's word
let settled = false; done.then(() => { settled = true; }, () => { settled = true; }); await settle(); assert.strictEqual(settled, false);
s.feed({t: "ev", seq: 8, topic: "acts", cid: p.body.cid, state: "done", result: {agent: {X1: "wait"}}}); await settle();
assert.deepStrictEqual(await done, {result: {agent: {X1: "wait"}}, accepted: true});
assert.strictEqual(api.STORE.marks("a")[0].state, "done"); assert.ok(api.ACTIONS.marked("a", "approve", "X1"));   // still on the card until the row comes
s.feed({t: "ev", seq: 9, topic: "rows", put: {a: row("a", 2, {cids: ["c-other", p.body.cid]})}}); await settle();
assert.strictEqual(api.STORE.marks("a").length, 0);
// the grace: no row comes, the mark goes after five seconds
const again = api.ACTIONS.call("/api/act", {task: "a"}, {act: "stop"}); const q = posts[1]; q.ok({accepted: true, cid: q.body.cid});
await settle(); s.feed({t: "ev", seq: 10, topic: "acts", cid: q.body.cid, state: "done", result: null}); await settle(); await again;
assert.strictEqual(api.STORE.marks("a").length, 1); await advance(4900); assert.strictEqual(api.STORE.marks("a").length, 1); await advance(200); assert.strictEqual(api.STORE.marks("a").length, 0);
""")

    def test_a_call_made_before_the_page_went_to_the_background_is_not_called_lost_while_it_is_there(self) -> None:
        # round 2 of the breaker: the wait for the outcome ran while the page had given its stream back, so a call done meanwhile was told as lost
        self.run_js(r"""
const docs = [];
globalThis.document = {visibilityState: "visible", addEventListener: (type, fn) => docs.push({type, fn})};
const fire = () => docs.filter((d) => d.type === "visibilitychange").forEach((d) => d.fn());
const api = boot(E);
const s = stream(calls[0]); s.feed({t: "hello", epoch: "e1", seq: 7}); await settle();
const call = api.ACTIONS.call("/api/act", {task: "a"}, {act: "pause"}); const p = posts[0]; p.ok({accepted: true, cid: p.body.cid}); await settle();
let err = null, got = null; call.then((v) => { got = v; }, (e) => { err = e; });
document.visibilityState = "hidden"; fire();
await advance(200000); assert.strictEqual(err, null);                           // in the background the wait does not run out
document.visibilityState = "visible"; fire();
await advance(10000); assert.strictEqual(err, null);                            // back: the outcome of meanwhile gets its moment
const t2 = stream(lastCall("/api/stream")); t2.feed({t: "hello", epoch: "e1", seq: 7}); t2.feed({t: "ev", seq: 8, topic: "acts", cid: p.body.cid, state: "done", result: {ok: 1}}); await settle();
assert.strictEqual(err, null); assert.deepStrictEqual(got.result, {ok: 1});
delete globalThis.document;
""")

    def test_a_failed_word_rejects_with_the_reason_and_what_the_old_error_carried_and_the_mark_goes(self) -> None:
        self.run_js(r"""
const api = boot(E);
const s = stream(calls[0]); s.feed({t: "hello", epoch: "e1", seq: 7}); await settle();
const call = api.ACTIONS.call("/api/batch", {task: "a", codes: ["X1"]}, {act: "approve", key: "batch", codes: ["X1", "X2"]});
assert.strictEqual(posts[0].body.step, "check"); assert.strictEqual(api.STORE.marks("a").length, 0);   // 1.9.4 (D7): the board looks at the code first; nothing is drawn until it says yes
posts[0].ok({ok: true}); await settle();
const p = posts[1]; p.ok({accepted: true, cid: p.body.cid}); const caught = call.then(() => null, (e) => e);
assert.ok(api.ACTIONS.marked("a", "approve", "X2"));                              // a batch marks every code in it
s.feed({t: "ev", seq: 8, topic: "acts", cid: p.body.cid, state: "failed", why: "a file changed", changed: ["X1"], fallback: "copy"}); await settle();
const error = await caught;
assert.strictEqual(error.message, "a file changed"); assert.deepStrictEqual(error.data, {fallback: "copy", changed: ["X1"]});
assert.strictEqual(api.STORE.marks("a").length, 0);                               // the control shows the reason where it always did; nothing red is left in the store
// an event that came before the answer "accepted" is not lost
const early = api.ACTIONS.call("/api/stop", {task: "a"}, {act: "stop"}); const q = posts[2]; early.catch(() => {});
s.feed({t: "ev", seq: 9, topic: "acts", cid: q.body.cid, state: "done", result: {stopped: true}}); await settle();
q.ok({accepted: true, cid: q.body.cid});
assert.deepStrictEqual((await early).result, {stopped: true});
// the old answer shape (no `accepted`: a preview, a busy server) is the answer as it was
const old = api.ACTIONS.call("/api/stop", {task: "a"}, {act: "stop"}); posts[3].ok({result: {x: 1}});
assert.deepStrictEqual(await old, {result: {x: 1}}); assert.strictEqual(api.STORE.marks("a")[0].state, "done"); await advance(5100); assert.strictEqual(api.STORE.marks("a").length, 0);
// a rejected post (HTTP error) drops the mark too
const bad = api.ACTIONS.call("/api/stop", {task: "a"}, {act: "stop"}); const badOne = assert.rejects(bad, /not paired/); posts[4].no("not paired", {unpaired: true});
await badOne; assert.strictEqual(api.STORE.marks("a").length, 0);
""")

    def test_a_wrong_code_is_refused_by_the_look_before_anything_is_drawn_or_held(self) -> None:  # 1.9.4 (D7)
        self.run_js(r"""
const api = boot(E);
const s = stream(calls[0]); s.feed({t: "hello", epoch: "e1", seq: 7}); await settle();
const one = api.ACTIONS.call("/api/act", {action: "approve-action", task: "a", step: "act", code: "ZZZZZZ"}, {act: "approve", key: "X1"});
const caught = one.then(() => null, (e) => e);
assert.strictEqual(posts.length, 1); assert.strictEqual(posts[0].body.step, "check"); assert.strictEqual(posts[0].body.hold, undefined);  // the look is no held call
assert.strictEqual(api.STORE.marks("a").length, 0);
posts[0].no("Wrong code.", {wrong: true}); const error = await caught;
assert.strictEqual(error.message, "Wrong code."); assert.strictEqual(error.data.wrong, true);
assert.strictEqual(api.STORE.marks("a").length, 0); assert.strictEqual(posts.length, 1);   // nothing was sent to be held, nothing is on the page
// a right code: the look, then the held call, as before
const two = api.ACTIONS.call("/api/act", {action: "approve-action", task: "a", step: "act", code: "ABC123"}, {act: "approve", key: "X1"}); two.catch(() => {});
posts[1].ok({ok: true}); await settle();
assert.strictEqual(posts.length, 3); assert.strictEqual(posts[2].body.step, "act"); assert.strictEqual(posts[2].body.hold, true);
assert.ok(api.ACTIONS.marked("a", "approve", "X1"));
// other acts are not looked at
api.ACTIONS.call("/api/stop", {task: "a"}, {act: "stop"}); assert.strictEqual(posts[3].body.step, undefined);
""")

    def test_a_call_of_the_super_view_gives_its_own_answer_an_ok_false_is_an_answer_not_an_error(self) -> None:
        self.run_js(r"""
const api = boot(E);
const s = stream(calls[0]); s.feed({t: "hello", epoch: "e1", seq: 7}); await settle();
// done: the whole answer the call without a cid gave
const one = api.ACTIONS.raw("/api/super/send", {task: "a", text: "hi"}, {act: "direct"}); const p = posts[0]; p.ok({accepted: true, cid: p.body.cid});
assert.ok(api.ACTIONS.marked("a", "direct"));
s.feed({t: "ev", seq: 8, topic: "acts", cid: p.body.cid, state: "done", result: null, answer: {ok: true, how: "sent", task: "a"}}); await settle();
assert.deepStrictEqual(await one, {ok: true, how: "sent", task: "a"});
// a refusal: state failed with the why, and the answer is still the answer (resolves, ok false); the mark goes at once
const two = api.ACTIONS.raw("/api/super/send", {task: "a", text: "hi"}, {act: "direct"}); const q = posts[1]; q.ok({accepted: true, cid: q.body.cid}); await settle();
s.feed({t: "ev", seq: 9, topic: "acts", cid: q.body.cid, state: "failed", why: "paused", status: 200, answer: {ok: false, why: "paused"}}); await settle();
assert.deepStrictEqual(await two, {ok: false, why: "paused"});
assert.strictEqual(api.STORE.marks("a", "direct").length, 1);                       // only the first (done, in its grace) is left
assert.ok(!api.STORE.marks("a", "direct").some((m) => m.cid === q.body.cid));
// a call that could not be made at all rejects with the server's own body as `data`
const three = api.ACTIONS.raw("/api/super/send", {task: "a", text: "hi"}, {act: "direct"}); const r = posts[2]; r.ok({accepted: true, cid: r.body.cid}); await settle();
const caught = three.then(() => null, (e) => e);
s.feed({t: "ev", seq: 10, topic: "acts", cid: r.body.cid, state: "failed", why: "it broke", status: 500, answer: {error: "it broke"}}); await settle();
const error = await caught; assert.strictEqual(error.message, "it broke"); assert.deepStrictEqual(error.data, {error: "it broke"}); assert.strictEqual(error.status, 500);
// the old answer (a preview, a busy server) is passed on as it is
const old = api.ACTIONS.raw("/api/super/history/act", {day: "d", action: "archive"}, {act: "history", key: "d", task: "super"}); assert.ok(api.ACTIONS.marked("super", "history", "d"));
posts[3].ok({ok: true}); assert.deepStrictEqual(await old, {ok: true});
// one call for several tasks (Archive) is a mark of each of them
api.ACTIONS.call("/api/archive", {tasks: ["a", "b"], step: "act"}, {act: "archive", tasks: ["a", "b"], task: "a"});
assert.ok(api.ACTIONS.marked("a", "archive")); assert.ok(api.ACTIONS.marked("b", "archive")); assert.ok(!api.ACTIONS.marked("c", "archive"));
""")

    def test_with_the_store_off_a_marked_call_is_just_the_post_without_a_cid(self) -> None:
        self.run_js(r"""
const api = boot({});
const call = api.ACTIONS.call("/api/stop", {task: "a"}, {act: "stop"});
assert.strictEqual(posts[0].body.cid, undefined); assert.ok(!api.ACTIONS.marked("a", "stop"));
posts[0].ok({result: 1}); assert.deepStrictEqual(await call, {result: 1});
""")

    def test_in_an_iframe_nothing_is_asked_and_the_lines_of_the_outer_page_move_the_rows(self) -> None:
        self.run_js(r"""
const api = boot(E, true);
assert.strictEqual(calls.length, 0); assert.strictEqual(sent[0].msg.harness, "want"); assert.deepStrictEqual(sent[0].msg.topics, ["rows", "acts"]);
const from = (source, msg) => listeners.forEach((l) => l.fn({data: {harness: "store", msg}, origin: "http://board", source}));
from({}, {t: "hello", epoch: "x", seq: 1, snap: {rows: {q: row("q", 1)}, order: ["q"]}});          // not from the parent window: not taken
assert.strictEqual(names(api), "a,b");
from(api.parent, {t: "hello", epoch: "e1", seq: 7, snap: {rows: {a: row("a", 1), b: row("b", 1)}, order: ["a", "b"]}});
assert.strictEqual(api.STORE.link(), "stream");
from(api.parent, {t: "ev", seq: 8, topic: "rows", put: {a: row("a", 2)}});
assert.strictEqual(api.STORE.get("a").v, 2);
from(api.parent, {t: "ev", seq: 8, topic: "rows", put: {a: row("a", 9)}});                         // dropped
assert.strictEqual(api.STORE.get("a").v, 2);
const asked = sent.length; from(api.parent, {t: "ev", seq: 12, topic: "rows", put: {a: row("a", 9)}});   // a gap: it asks the outer page again
assert.strictEqual(sent.length, asked + 1); assert.strictEqual(sent[asked].msg.harness, "want");
await advance(120000); assert.strictEqual(calls.length, 0);                                            // never a request of its own
""")

    def test_the_outer_page_hands_the_lines_to_an_iframe_that_asks(self) -> None:
        self.run_js(r"""
const api = boot(E); const got = [];
const frameWin = {postMessage: (msg, origin) => got.push(msg)};
listeners.forEach((l) => l.fn({data: {harness: "want", topics: ["rows"]}, origin: "http://board", source: frameWin}));
assert.strictEqual(got[0].harness, "store"); assert.strictEqual(got[0].msg.t, "hello"); assert.deepStrictEqual(Object.keys(got[0].msg.snap.rows), ["a", "b"]);
const s = stream(calls[0]); s.feed({t: "hello", epoch: "e1", seq: 7});
s.feed({t: "ev", seq: 8, topic: "rows", put: {a: row("a", 2)}}); await settle();
assert.ok(got.some((g) => g.msg.t === "ev" && g.msg.seq === 8));
""")


    def test_a_side_topic_opens_the_stream_again_with_the_list_and_its_lines_have_no_number(self) -> None:
        self.run_js(r"""
const api = boot(E), S = api.STORE;
const first = stream(calls[0]); first.feed({t: "hello", epoch: "e1", seq: 7}); await settle();
assert.strictEqual(S.sideOk("super"), false);
S.want("super", true); S.want("super", true); await advance(100);                            // twice: one new stream
assert.strictEqual(calls.length, 2); assert.deepStrictEqual(calls[1].body, asked(calls[1], {topics: ["rows", "acts", "super"], since: 7, epoch: "e1"}));
const s = stream(calls[1]); s.feed({t: "hello", epoch: "e1", seq: 7}); await settle();
assert.strictEqual(S.sideOk("super"), false);                                                // the stream is up, the first line of the topic has not come
const heard = []; S.onSide((topic, data) => heard.push(topic + ":" + (data && data.queue ? data.queue.items.length : "-")));
s.feed({t: "ev", topic: "super", queue: {items: [1, 2]}, talk: {state: "idle", spent: 0, messages: {ids: [1, 2], put: [{id: 1, text: "a"}, {id: 2, text: "b"}]}, asks: {ids: [], put: []}, says: []}});
await settle();
assert.strictEqual(S.sideOk("super"), true); assert.strictEqual(S.seq(), 7);                  // no number: `seq` does not move and there is no gap
assert.deepStrictEqual(heard, ["super:2"]);
assert.deepStrictEqual(S.side("super").talk.messages.map((m) => m.text), ["a", "b"]);
s.feed({t: "ev", seq: 8, topic: "rows", put: {a: row("a", 2)}});                             // the next number is still the next number
s.feed({t: "ev", topic: "super", talk: {spent: 0.5, messages: {ids: [1, 2, 3], put: [{id: 2, text: "b2"}, {id: 3, text: "c"}]}}});
await settle();
assert.strictEqual(S.seq(), 8); assert.strictEqual(S.get("a").v, 2); assert.strictEqual(calls.length, 2);
const held = S.side("super");
assert.deepStrictEqual(held.queue, {items: [1, 2]});                                         // the queue was not in that line: the one held stays
assert.deepStrictEqual(held.talk.messages.map((m) => m.text), ["a", "b2", "c"]); assert.strictEqual(held.talk.spent, 0.5); assert.strictEqual(held.talk.state, "idle");
s.feed({t: "ev", topic: "super", talk: {messages: {ids: [3, 1], put: []}, says: [{id: "s"}]}}); await settle();       // an entry that left, a list that came whole
assert.deepStrictEqual(S.side("super").talk.messages.map((m) => m.id), [3, 1]); assert.deepStrictEqual(S.side("super").talk.says, [{id: "s"}]);
// letting go and asking again at once: the stream was never opened again, the topic is still carried, nothing is lost
assert.strictEqual(S.sideOk("super"), true);
const before = calls.length; S.want("super", false); S.want("super", true); await advance(100);
assert.strictEqual(calls.length, before); assert.strictEqual(S.sideOk("super"), true);
S.want("super", false); await advance(100);                                                     // really let go: the stream opens again without it
assert.deepStrictEqual(lastCall("/api/stream").body.topics, ["rows", "acts"]);
const u = stream(lastCall("/api/stream")); u.feed({t: "hello", epoch: "e1", seq: 8}); await settle();
assert.strictEqual(S.sideOk("super"), false);                                                    // a new stream says its first line again
u.end(); await advance(10); assert.strictEqual(S.link() === "stream", false);                  // the stream is gone: the page polls again
""")

    def test_a_live_topic_is_handed_to_its_watchers_and_a_dropped_stream_asks_for_the_poll(self) -> None:
        self.run_js(r"""
const api = boot(E), S = api.STORE;
let s = stream(calls[0]); s.feed({t: "hello", epoch: "e1", seq: 7}); await settle();
const got = []; S.onSide((topic, data) => got.push([topic, data.rev]));
S.want("live:alpha", true); S.want("live:beta", true); await advance(100);
assert.deepStrictEqual(lastCall("/api/stream").body.topics, ["rows", "acts", "live:alpha", "live:beta"]);
s = stream(lastCall("/api/stream")); s.feed({t: "hello", epoch: "e1", seq: 7});
s.feed({t: "ev", topic: "live:alpha", live: {rev: "r1", items: []}}); await settle();
assert.deepStrictEqual(got, [["live:alpha", "r1"]]); assert.strictEqual(S.sideOk("live:alpha"), true); assert.strictEqual(S.sideOk("live:beta"), false);
S.want("live:beta", false); await advance(100);                                              // one task less: the list changes again
assert.deepStrictEqual(lastCall("/api/stream").body.topics, ["rows", "acts", "live:alpha"]);
const t = stream(lastCall("/api/stream")); t.feed({t: "hello", epoch: "e1", seq: 7}); await settle();
assert.strictEqual(S.sideOk("live:alpha"), false);                                           // a new stream says its first line again
t.feed({t: "ev", topic: "live:alpha", live: {rev: "r2"}}); await settle(); assert.strictEqual(S.sideOk("live:alpha"), true);
t.end(); await advance(10); assert.strictEqual(S.link() === "stream", false); assert.strictEqual(S.sideOk("live:alpha"), false);
const poll = lastCall("/api/state"); assert.deepStrictEqual(poll.body.topics, ["rows", "acts"]);   // the long poll carries only the numbered topics
""")

    def test_a_task_topic_is_a_side_topic_with_lines_and_no_number(self) -> None:
        self.run_js(r"""
const api = boot(E), S = api.STORE;
let s = stream(calls[0]); s.feed({t: "hello", epoch: "e1", seq: 7}); await settle();
const got = []; S.onSide((topic, data, line) => got.push([topic, line.mark]));
assert.strictEqual(S.sideOk("task:alpha"), false);
S.want("task:alpha", true); await advance(100);
assert.deepStrictEqual(lastCall("/api/stream").body.topics, ["rows", "acts", "task:alpha"]);
s = stream(lastCall("/api/stream")); s.feed({t: "hello", epoch: "e1", seq: 7});
s.feed({t: "ev", topic: "task:alpha", mark: 3, v: 2}); await settle();
assert.deepStrictEqual(got, [["task:alpha", 3]]); assert.strictEqual(S.sideOk("task:alpha"), true); assert.strictEqual(S.seq(), 7);
s.end(); await advance(10); assert.strictEqual(S.sideOk("task:alpha"), false);              // the stream is gone: the page's timers ask again
""")

    def test_the_ready_topics_hold_the_whole_answer_each_time_and_their_watchers_hear_it(self) -> None:
        self.run_js(r"""
const api = boot(E), S = api.STORE;
let s = stream(calls[0]); s.feed({t: "hello", epoch: "e1", seq: 7}); await settle();
const got = []; S.onSide((topic, data) => got.push([topic, data && data.n]));
S.want("ready", true); S.want("ready:live", true); await advance(100);
assert.deepStrictEqual(lastCall("/api/stream").body.topics, ["rows", "acts", "ready", "ready:live"]);
s = stream(lastCall("/api/stream")); s.feed({t: "hello", epoch: "e1", seq: 7});
assert.strictEqual(S.sideOk("ready"), false);
s.feed({t: "ev", topic: "ready", ready: {n: 1, checks: []}}); await settle();
assert.strictEqual(S.sideOk("ready"), true); assert.strictEqual(S.sideOk("ready:live"), false); assert.strictEqual(S.seq(), 7);   // no number, no gap
s.feed({t: "ev", topic: "ready:live", ready: {n: 2}}); s.feed({t: "ev", topic: "ready", ready: {n: 3}}); await settle();
assert.deepStrictEqual(got, [["ready", 1], ["ready:live", 2], ["ready", 3]]);
assert.deepStrictEqual(S.side("ready"), {n: 3}); assert.deepStrictEqual(S.side("ready:live"), {n: 2}); assert.strictEqual(S.side("live:x"), null);
S.want("ready:live", false); await advance(100);                                              // the live reader left: the stream opens again without it
assert.deepStrictEqual(lastCall("/api/stream").body.topics, ["rows", "acts", "ready"]);
""")

    def test_an_iframe_asks_for_a_side_topic_and_the_outer_page_gives_it_only_that_frame_its_lines(self) -> None:
        self.run_js(r"""
const api = boot(E), S = api.STORE; const got = [], other = [];
const frameWin = {postMessage: (msg) => got.push(msg)}, otherWin = {postMessage: (msg) => other.push(msg)};
const want = (win, topics) => listeners.forEach((l) => l.fn({data: {harness: "want", topics}, origin: "http://board", source: win}));
let s = stream(calls[0]); s.feed({t: "hello", epoch: "e1", seq: 7}); await settle();
want(frameWin, ["rows", "acts", "live:alpha"]); want(otherWin, ["rows", "acts"]); await advance(100);
assert.deepStrictEqual(lastCall("/api/stream").body.topics, ["rows", "acts", "live:alpha"]);
s = stream(lastCall("/api/stream")); s.feed({t: "hello", epoch: "e1", seq: 7}); await settle();
assert.ok(got.some((g) => g.msg.t === "hello" && g.msg.fresh === true));                       // the frames are told a new stream began
s.feed({t: "ev", topic: "live:alpha", live: {rev: "r1"}}); s.feed({t: "ev", topic: "live:zed", live: {rev: "z"}});
s.feed({t: "ev", seq: 8, topic: "rows", put: {a: row("a", 2)}}); await settle();
assert.ok(got.some((g) => g.msg.topic === "live:alpha")); assert.ok(!got.some((g) => g.msg.topic === "live:zed"));
assert.ok(!other.some((g) => g.msg.topic === "live:alpha")); assert.ok(other.some((g) => g.msg.seq === 8));   // the other frame got the rows only
want(frameWin, ["rows", "acts"]); await advance(100);                                          // the frame let go: the list is the base again
assert.deepStrictEqual(lastCall("/api/stream").body.topics, ["rows", "acts"]);
// the frame's side
calls = []; sent.length = 0;
const framed = boot(E, true), F = framed.STORE; const heard = [];
F.onSide((topic, data) => heard.push(topic + ":" + data.rev));
F.want("live:alpha", true);
assert.deepStrictEqual(sent[sent.length - 1].msg.topics, ["rows", "acts", "live:alpha"]);
const from = (msg) => listeners.forEach((l) => l.fn({data: {harness: "store", msg}, origin: "http://board", source: framed.parent}));
from({t: "hello", epoch: "e1", seq: 7, fresh: true, snap: {rows: {a: row("a", 1)}, order: ["a"]}});
from({t: "ev", topic: "live:alpha", live: {rev: "r1"}});
assert.deepStrictEqual(heard.slice(-1), ["live:alpha:r1"]); assert.strictEqual(F.sideOk("live:alpha"), true); assert.strictEqual(F.seq(), 7);
from({t: "hello", epoch: "e1", seq: 7, snap: {rows: {a: row("a", 1)}, order: ["a"]}});           // the outer page made this one up from what it holds: the topic stays carried
assert.strictEqual(F.sideOk("live:alpha"), true);
from({t: "hello", epoch: "e1", seq: 7, fresh: true, snap: {rows: {a: row("a", 1)}, order: ["a"]}}); assert.strictEqual(F.sideOk("live:alpha"), false);
assert.strictEqual(calls.length, 0);
""")


class ReadyUiTests(unittest.TestCase):
    """readyui.js `READY.fetch` (1.9.x): the answer of /api/ready from the stream's `ready` and `ready:live` topics when it carries them, else the call as before."""

    def run_js(self, body: str) -> None:
        if not NODE:
            self.skipTest("node is not installed")
        script = r"""
const assert = require("assert"), fs = require("fs");
const code = fs.readFileSync(process.argv[2] + "/readyui.js", "utf8");
let now = 0; const timers = [];
const fakeSet = (f, ms) => { const t = {f, at: now + ms, on: true}; timers.push(t); return t; };
const fakeClear = (t) => { if (t) t.on = false; };
const advance = (ms) => { const end = now + ms; for (;;) { const next = timers.filter((t) => t.on && t.at <= end).sort((a, b) => a.at - b.at)[0]; if (!next) break; now = next.at; next.on = false; next.f(); } now = end; };
const calls = [], wants = [], watchers = [];
const seen = new Set();
const STORE = {on: () => true, want: (topic, on) => wants.push([topic, on]), sideOk: (topic) => seen.has(topic), onSide: (fn) => watchers.push(fn)};
const SERVE = {call: (path, body, seconds) => { calls.push([path, body, seconds]); return Promise.resolve({asked: true}); }};
const push = (topic, data) => { seen.add(topic); watchers.forEach((fn) => fn(topic, data, {})); };
const READY = new Function("STORE", "SERVE", "setTimeout", "clearTimeout", code + "\nreturn READY;")(STORE, SERVE, fakeSet, fakeClear);
(async () => {
""" + body + r"""
})().then(() => console.log('ok'), (e) => { console.error(e); process.exit(1); });
"""
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "check.js"
            file.write_text(script, encoding="utf-8")
            done = subprocess.run([NODE, str(file), str(WEB)], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)
        self.assertIn("ok", done.stdout)

    def test_it_asks_until_the_stream_carries_the_topic_and_then_reads_what_was_pushed(self) -> None:
        self.run_js(r"""
let a = await READY.fetch(false, 8);
assert.deepStrictEqual(calls, [["/api/ready", {}, 8]]); assert.strictEqual(a.asked, true);          // no line yet: the call as before
assert.deepStrictEqual(wants, [["ready", true]]);
const heard = []; READY.onAnswer((data, live) => heard.push([data.n, live]));
push("ready", {n: 1});
a = await READY.fetch(false, 8); assert.strictEqual(a.n, 1); assert.strictEqual(calls.length, 1);   // from the topic: nothing asked
push("ready:live", {n: 2});
a = await READY.fetch(false, 8); assert.strictEqual(a.n, 2);                                         // a quiet reader takes the live answer, the newer
assert.deepStrictEqual(heard, [[1, false], [2, true]]);
""")

    def test_a_live_reader_holds_the_live_topic_for_a_while_after_its_last_question(self) -> None:
        self.run_js(r"""
await READY.fetch(true, 8);
assert.deepStrictEqual(calls[0], ["/api/ready", {live: true}, 8]); assert.deepStrictEqual(wants, [["ready:live", true]]);
push("ready:live", {n: 5});
assert.strictEqual((await READY.fetch(true, 8)).n, 5); assert.strictEqual(calls.length, 1);
advance(20000); await READY.fetch(true, 8); advance(20000);                                         // asked again: the hold starts over
assert.deepStrictEqual(wants.filter((w) => w[1] === false), []);
advance(11000);                                                                                      // 30 s after the last question: let go
assert.deepStrictEqual(wants.filter((w) => w[1] === false), [["ready:live", false]]);
const again = await READY.fetch(true, 8); assert.strictEqual(again.asked, true);                    // the held answer is gone with the topic: asked
""")

    def test_a_closed_enter_screen_lets_the_live_topic_go_at_once(self) -> None:
        self.run_js(r"""
await READY.fetch(true, 8);
assert.deepStrictEqual(wants, [["ready:live", true]]);
READY.release();                                                                                     // the Enter screen closed
assert.deepStrictEqual(wants.filter((w) => w[1] === false), [["ready:live", false]]);
advance(31000);                                                                                      // the hold's timer was cleared: no second let-go
assert.deepStrictEqual(wants.filter((w) => w[1] === false), [["ready:live", false]]);
""")
        enter = (WEB / "enter.js").read_text(encoding="utf-8")
        self.assertIn("READY.release()", enter[enter.index("function finish("):enter.index("function finish(") + 400])

    def test_with_no_store_it_is_the_plain_call(self) -> None:
        if not NODE:
            self.skipTest("node is not installed")
        text = (WEB / "readyui.js").read_text(encoding="utf-8")
        self.assertIn('typeof STORE !== "undefined" && STORE.on()', text)  # a page with no store (the setup page, a saved copy) never touches it
        self.assertIn('SERVE.call("/api/ready", live ? {live: true} : {}, seconds || 8)', text)


class InFrontTests(unittest.TestCase):
    """common.js `inFront(fn, ms)` (1.9.x): a chained timer that does not run while the page is hidden; it runs when the page shows again."""

    def test_a_hidden_page_waits_for_the_page_to_show_and_a_shown_page_runs_after_the_time(self) -> None:
        if not NODE:
            self.skipTest("node is not installed")
        text = (WEB / "common.js").read_text(encoding="utf-8")
        script = r"""
const assert = require("assert");
const text = %s;
const body = text.slice(text.indexOf("function inFront"), text.indexOf("function pollEvery"));
let now = 0; const timers = [], listeners = [];
const document = {hidden: false, addEventListener: (type, fn) => listeners.push({type, fn, on: true}), removeEventListener: (type, fn) => listeners.forEach((l) => { if (l.fn === fn) l.on = false; })};
const setTimeout = (f, ms) => { const t = {f, at: now + ms, on: true}; timers.push(t); return t; };
const advance = (ms) => { const end = now + ms; for (;;) { const next = timers.filter((t) => t.on && t.at <= end).sort((a, b) => a.at - b.at)[0]; if (!next) break; now = next.at; next.on = false; next.f(); } now = end; };
const inFront = new Function("document", "setTimeout", body + "\nreturn inFront;")(document, setTimeout);
const ran = [];
inFront(() => ran.push("a"), 1000); advance(999); assert.deepStrictEqual(ran, []); advance(2); assert.deepStrictEqual(ran, ["a"]);   // in front: after the time
document.hidden = true;
inFront(() => ran.push("b"), 1000); advance(5000); assert.deepStrictEqual(ran, ["a"]);                                   // hidden: nothing, however long
const show = listeners.filter((l) => l.on); assert.strictEqual(show.length, 1);
show[0].fn(); assert.deepStrictEqual(ran, ["a"]);                                                                         // a change that leaves it hidden is not a show
document.hidden = false; show[0].fn(); assert.deepStrictEqual(ran, ["a", "b"]); assert.strictEqual(listeners.filter((l) => l.on).length, 0);
console.log("ok");
""" % json.dumps(text)
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "check.js"
            file.write_text(script, encoding="utf-8")
            done = subprocess.run([NODE, str(file)], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)
        self.assertIn("ok", done.stdout)

    def test_the_chained_timers_of_the_pages_go_through_it(self) -> None:
        for name, needle in (("term.js", "inFront(() => follow(tab), POLL)"), ("dock.js", "inFront(watchCompany, COMPANY_EVERY)"), ("dock.js", "inFront(watchStale,"),
                             ("topmenu.js", "readTimer = inFront("), ("run.js", "inFront(tick,"), ("wizard.js", "inFront(loop, 2000)"), ("live.js", "inFront(() => { p.timer = 0; p.ask(); }, SA_WAIT)")):
            self.assertIn(needle, (WEB / name).read_text(encoding="utf-8"), name)
        self.assertIn("document.hidden || unseen()", (WEB / "term.js").read_text(encoding="utf-8"))  # the watch of the running jobs
        self.assertIn("streamed() || document.hidden", (WEB / "super.js").read_text(encoding="utf-8"))  # the Super poll that stands in for a stream that is down


class ShapeTests(unittest.TestCase):
    def test_the_page_scripts_are_listed_after_serve_and_the_pages_start_the_store(self) -> None:
        from modules.task import taskhtml

        board = taskhtml.board_page([], "now", 3, {"actions": [], "refresh": 3})
        for page in (board,):
            self.assertLess(page.index("const SERVE = "), page.index("const STORE = "))
            self.assertLess(page.index("const STORE = "), page.index("const ACTIONS = "))
        self.assertIn("STORE.start(DATA)", (WEB / "board.js").read_text(encoding="utf-8"))
        self.assertIn("STORE.start(DATA)", (WEB / "desk.js").read_text(encoding="utf-8"))
        source = (WEB.parent / "taskhtml.py").read_text(encoding="utf-8")
        self.assertEqual(len(re.findall(r'"serve.js", "store.js", "actions.js"', source)), 3)  # the board, the task page, and the static task page (chat.js and serve.js call ACTIONS there too; the store is never started)

    def test_the_header_and_the_pairing_wait_are_serve_js_own(self) -> None:
        serve = (WEB / "serve.js").read_text(encoding="utf-8")
        self.assertIn('const wire = (path, body, signal) => ready.then(() => fetch(path, {method: "POST"', serve)
        self.assertIn('"X-Harness-Board": "1"', serve[serve.index("const wire ="):serve.index("function call(")])
        for name in ("store.js", "actions.js"):
            self.assertNotIn("X-Harness-Board", (WEB / name).read_text(encoding="utf-8"))


REAL = r"""
const assert = require("assert"), fs = require("fs");
const dir = process.argv[2];
const read = (name) => fs.readFileSync(dir + "/" + name, "utf8");
const settle = () => new Promise((r) => setImmediate(r));
const fetched = [], statuses = [];
// the pairing: every /api/status waits until the test answers it
const fetch_ = (path, opts) => {
  fetched.push({path, opts: opts || {}});
  if (path === "/api/status") return new Promise((res) => statuses.push(() => res({ok: true, json: () => Promise.resolve({paired: true, started: "", now: ""})})));
  return new Promise(() => {});   // the stream or a call that never answers
};
const answerPairing = async () => { for (let i = 0; i < 10; i++) { await settle(); statuses.splice(0).forEach((f) => f()); } };
const win = {addEventListener() {}}; win.parent = win;
const node = () => ({lastChild: {}, append() {}, remove() {}, addEventListener() {}, setAttribute() {}, classList: {add() {}, remove() {}, toggle() {}}, replaceChildren() {}, dataset: {}, textContent: "", querySelector: () => null});
const document = {body: node(), activeElement: null, addEventListener() {}, removeEventListener() {}, querySelector: () => null, documentElement: {lang: "en"}};
function load(names, data) {
  const make = new Function("DATA", "document", "window", "location", "history", "fetch", "t", "h", "isEnter", "plainWords", "copyCommand", "CHAT", "AUTORUN", "DOCK", "TERM", "requestAnimationFrame", "addEventListener",
    names.map(read).join("\n") + "\nreturn {SERVE, " + (names.includes("store.js") ? "STORE" : "") + "};");
  return make(data, document, win, {hash: "", pathname: "/", origin: "http://board", reload() {}}, {replaceState() {}}, fetch_, (k) => k, () => node(), () => false, (x) => x, () => {}, {}, {}, {}, {}, (f) => setTimeout(f, 0), () => {});
}
"""


class RealServeTests(unittest.TestCase):
    def run_js(self, body: str) -> None:
        if not NODE:
            self.skipTest("node is not installed")
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "check.js"
            file.write_text(REAL + "\n(async () => {\n" + body + "\n})().then(() => (console.log('ok'), process.exit(0)), (e) => { console.error(e); process.exit(1); });\n", encoding="utf-8")
            done = subprocess.run([NODE, str(file), str(WEB)], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)
        self.assertIn("ok", done.stdout)

    def test_the_real_serve_js_wire_is_a_promise_waits_for_the_pairing_and_sends_the_header(self) -> None:
        self.run_js(r"""
const {SERVE} = load(["serve.js"], {serve: {actions: []}});
const call = SERVE.wire("/api/stream", {topics: ["rows"]}, undefined);
assert.ok(call instanceof Promise); assert.strictEqual(typeof call.then, "function");
await settle(); assert.ok(!fetched.some((f) => f.path === "/api/stream"));      // the pairing has not answered: nothing is sent yet
await answerPairing();
const sent = fetched.find((f) => f.path === "/api/stream"); assert.ok(sent);
assert.strictEqual(sent.opts.method, "POST"); assert.strictEqual(sent.opts.headers["X-Harness-Board"], "1");
assert.deepStrictEqual(JSON.parse(sent.opts.body), {topics: ["rows"]});
assert.strictEqual(SERVE.open(), false);                                            // `open` is still the question "is a window open"
assert.strictEqual(typeof SERVE.open(), "boolean");
""")

    def test_the_real_store_opens_the_stream_through_the_real_serve_js(self) -> None:
        self.run_js(r"""
const data = {core: "hub", epoch: "e1", seq: 4, rows: [], serve: {actions: []}};
const {SERVE, STORE} = load(["serve.js", "store.js"], data);
STORE.start(data);
await answerPairing();
const sent = fetched.find((f) => f.path === "/api/stream"); assert.ok(sent, "no request to /api/stream");
assert.strictEqual(sent.opts.headers["X-Harness-Board"], "1");
const body = JSON.parse(sent.opts.body);
assert.deepStrictEqual(body, {topics: ["rows", "acts"], since: 4, epoch: "e1", page: body.page, visible: true, n: body.n}); assert.ok(body.page.length >= 6); assert.ok(Number.isInteger(body.n));
""")


if __name__ == "__main__":
    unittest.main()
