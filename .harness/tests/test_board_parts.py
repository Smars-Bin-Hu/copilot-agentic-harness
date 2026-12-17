"""The task page in parts (1.9.x, delivery 2, design section 12): web/parts.js is the loader, desk.js takes what it needs from it.
The real parts.js runs in node with fakes (a POST whose answers the test gives, a clock of timers, a row of STORE); the pieces of desk.js that use it are cut out of the source by their marks `// 1.9.x parts: begin` and `end`
and run with fakes around them. Covered only by reading: that the real endpoint answers as the fake does (the server half has its own tests), and the look of the spinner and of the "Loading" line."""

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
CORE = Path(__file__).resolve().parents[1] / "engine" / "core"
NODE = shutil.which("node")


def source(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


PRELUDE = r"""
const assert = require("assert");
const PARTS = new Function(%s + "; return PARTS;")();
let now = 0; const timers = [];
const later = (f, ms) => { const t = {f, at: now + ms, on: true}; timers.push(t); return t; };
const cancel = (t) => { if (t) t.on = false; };
const settle = async () => { for (let i = 0; i < 8; i++) await new Promise((r) => setImmediate(r)); };
const advance = async (ms) => { const end = now + ms; for (;;) { await settle(); const next = timers.filter((t) => t.on && t.at <= end).sort((a, b) => a.at - b.at)[0]; if (!next) break; now = next.at; next.on = false; next.f(); } now = end; await settle(); };
// a fake POST /api/part: each call waits for the test to answer it
const posts = []; let most = 0, open = 0;
const post = (path, body) => new Promise((ok, no) => { open++; most = Math.max(most, open); posts.push({path, body, ok: (a) => { open--; ok(a); }, no: (e) => { open--; no(e); }}); });
const last = () => posts[posts.length - 1];
const sent = () => posts.map((p) => p.body.part);
async function answer(value, v) { const p = posts.find((x) => !x.done); p.done = true; p.ok(value === "same" ? {same: true} : {v, value}); await settle(); return p; }
const ALL = ["core", "access", "trace", "review", "changes", "files", "runs", "scripts", "docs", "test", "intake", "rounds", "tree"];
const placeholder = () => ({name: "t1", kind: "dev", status: "open", round: 1, as_of: "a", waited_s: 5, docs_core: [{name: "TASK.md", md: "core"}], hints: {review: true}, parts: Object.fromEntries(ALL.map((n) => [n, n === "core" ? 1 : 0])),
  docs: [], allow: null, links: [], link_types: [], changes: {files: [], deletes: [], unchanged_files: []}, commit: null, files: [], scripts: null, evidence: [], calls: [], review: {n: 0, passes: 0, rounds: []}, trace: {entries: [], cut: 0, tree: null}, test: null, intake: null, rounds: []});
const heldParts = (over) => Object.assign(Object.fromEntries(ALL.map((n) => [n, n === "tree" ? 0 : 1])), over || {});   // every part but the tree held at v 1
function make(extra) {
  const env = Object.assign({task: "t1", target: placeholder(), post, later, cancel, seen: () => true, rowV: () => 1, epoch: () => "e1", arrived: [], same: [], errors: []}, extra || {});
  env.parts = env.parts || env.target.parts;
  env.onPart = (part, info) => env.arrived.push([part, info.forced]);
  env.onSame = (part) => env.same.push(part);
  env.onError = (error) => env.errors.push(error);
  return Object.assign(PARTS.create(env), {env, desk: env.target});
}
"""


class PartsTests(unittest.TestCase):
    def run_js(self, body: str) -> None:
        if not NODE:
            self.skipTest("node is not installed")
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "check.js"
            file.write_text((PRELUDE % json.dumps(source("parts.js"))) + "\n(async () => {\n" + body + "\n})().then(() => console.log('ok'), (e) => { console.error(e); process.exit(1); });\n", encoding="utf-8")
            done = subprocess.run([NODE, str(file)], capture_output=True, text=True, check=False, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)
        self.assertIn("ok", done.stdout)

    # ---- the loader ----
    def test_the_order_and_one_request_at_a_time(self) -> None:
        self.run_js(r"""
const L = make(); L.focus("overview", false); L.start(); await settle();
const order = [];
for (let i = 0; i < 11; i++) { assert.strictEqual(posts.filter((p) => !p.done).length, 1); order.push(last().body.part); assert.strictEqual(last().body.have, 0); await answer({}, 1); }
assert.deepStrictEqual(order, ["access", "trace", "review", "changes", "files", "runs", "scripts", "docs", "test", "intake", "rounds"]);   // the order of 12.3; tree is not asked for
assert.strictEqual(most, 1); assert.strictEqual(posts.length, 11);                                                                          // never two at once, nothing more to ask
assert.ok(posts.every((p) => p.path === "/api/part" && p.body.task === "t1"));
""")

    def test_the_parts_of_the_open_tab_come_first_and_a_click_jumps_the_queue(self) -> None:
        self.run_js(r"""
const L = make(); L.focus("scripts", false); L.start(); await settle();
assert.strictEqual(last().body.part, "scripts"); await answer({scripts: {dev: [], test: []}}, 1);
assert.strictEqual(last().body.part, "files"); await answer({files: []}, 1);
assert.strictEqual(last().body.part, "access");                    // then the usual order; scripts and files are done
// the person clicks Test and then Review while access is on the way: the clicked tab's parts go before the rest, the last click first
L.focus("test", false); L.focus("review", false); await settle();
assert.strictEqual(posts.filter((p) => !p.done).length, 1);        // access is still the one in flight
await answer({allow: null}, 1);
assert.strictEqual(last().body.part, "review"); await answer({review: {n: 0, passes: 0, rounds: []}}, 1);
assert.strictEqual(last().body.part, "test");
""")

    def test_same_keeps_the_part_and_its_v_and_a_late_answer_does_not_cover_a_newer_one(self) -> None:
        self.run_js(r"""
const L = make({parts: heldParts({review: 3})}); L.env.target.review = {n: 2, passes: 1, rounds: []};
const core = (v) => answer({name: "t1", docs_core: [], hints: {}, parts: {}}, v);
L.focus("review", false); L.start(); L.poll(); await settle();
assert.strictEqual(L.loaded("review"), true);
assert.strictEqual(posts[0].body.part, "core"); await core(2);
const review = posts.find((p) => p.body.part === "review" && !p.done); assert.strictEqual(review.body.have, 3);
await answer("same"); assert.strictEqual(L.version("review"), 3); assert.deepStrictEqual(L.env.target.review, {n: 2, passes: 1, rounds: []}); assert.deepStrictEqual(L.env.same, ["review"]);
// the next ask: an answer with a v below the held one (a late one) is dropped, and so is an equal one
L.poll(); await settle(); await core(3); await answer({review: {n: 9, passes: 9, rounds: []}}, 2);
assert.strictEqual(L.version("review"), 3); assert.strictEqual(L.env.target.review.n, 2);
L.poll(); await settle(); await core(4); await answer({review: {n: 8, passes: 8, rounds: []}}, 3);
assert.strictEqual(L.env.target.review.n, 2);                       // equal: dropped
assert.ok(!L.env.arrived.some((a) => a[0] === "review"));            // and the page was not told
L.poll(); await settle(); await core(5); await answer({review: {n: 7, passes: 1, rounds: []}}, 4);
assert.strictEqual(L.env.target.review.n, 7); assert.strictEqual(L.version("review"), 4);
""")

    def test_the_poll_asks_for_the_core_and_the_open_tabs_parts_with_have_and_ends_when_they_are_drawn(self) -> None:
        self.run_js(r"""
const L = make({parts: heldParts({changes: 4, files: 2})}); L.focus("files", false); L.start(); await settle();
assert.strictEqual(posts.length, 0);                                 // everything is held: nothing to ask in the background
let done = false; const p = L.poll().then(() => { done = true; }); await settle();
const open = () => posts.filter((x) => !x.done).map((x) => [x.body.part, x.body.have]);
assert.deepStrictEqual(open(), [["core", 1]]);                       // one at a time: the rest of the poll is queued
await answer({name: "t1", docs_core: [], hints: {}, parts: {}}, 2); assert.strictEqual(L.env.arrived.filter((a) => a[0] === "core" && a[1] === true).length, 1);
assert.deepStrictEqual(open(), [["files", 2]]); assert.strictEqual(done, false);
await answer("same"); assert.deepStrictEqual(open(), [["changes", 4]]); await answer("same"); await p;
assert.strictEqual(done, true);
// a second poll while one is on the way is queued behind it, a third is the same ask as the second
L.poll(); L.poll(); await settle(); assert.strictEqual(posts.filter((x) => !x.done && x.body.part === "core").length, 1); assert.strictEqual(L.state().queued.filter((x) => x === "core").length, 1);
""")

    def test_the_asks_carry_shown_for_the_open_tabs_parts_and_look_only_when_said_so(self) -> None:
        self.run_js(r"""
const L = make({parts: heldParts({changes: 4, files: 2}), now: () => now}); L.focus("files", false); L.start(); await settle();
let bodies = [];
const drain = async () => { await settle(); while (posts.some((p) => !p.done)) { bodies.push(Object.assign({}, posts.find((p) => !p.done).body)); await answer("same"); } };
const flags = () => bodies.map((b) => [b.part, b.look === true, b.shown === true]);
L.poll(); await drain();
assert.deepStrictEqual(flags(), [["core", false, false], ["files", false, true], ["changes", false, true]]);   // the poll: shown for the tab's parts, never look
assert.ok(bodies.every((b) => b.look === undefined || b.look === true));                                      // a flag is there only when true
bodies = []; await advance(3000); L.poll(); await drain();
assert.deepStrictEqual(flags(), [["core", false, false], ["files", false, true], ["changes", false, true]]);
bodies = []; await advance(25000); L.poll(); await drain();                                                    // a long gap between two polls (a slow machine) is no look: nothing is guessed from time
assert.deepStrictEqual(flags(), [["core", false, false], ["files", false, true], ["changes", false, true]]);
bodies = []; await advance(1); L.poll(); await drain(); assert.ok(flags().every((f) => !f[1]));
bodies = []; L.poll(); await drain();
assert.deepStrictEqual(flags(), [["core", false, false], ["files", false, true], ["changes", false, true]]);
bodies = []; L.look(); L.poll(); await drain();                                                                // desk.js calls look() when the page is shown again
assert.ok(flags().every((f) => f[1]));
bodies = []; L.poll({look: true}); await drain();
assert.ok(flags().every((f) => f[1]));
bodies = []; L.focus("scripts", false); await drain();                                                         // the person opens a tab: its parts are asked first, as a look
assert.deepStrictEqual(flags(), [["scripts", true, true], ["files", true, true]]);
bodies = []; L.focus("scripts", false); await drain(); assert.deepStrictEqual(bodies, []);                     // the same tab again: nothing
bodies = []; L.focus("overview", true); await drain();                                                          // an earlier round: `rounds`
assert.deepStrictEqual(flags(), [["rounds", true, true]]);
bodies = []; L.focus("files", false); await drain(); bodies = [];
await advance(30000); await drain();                                                                            // the 30 s round: a part that is not the open tab's, with no flag
assert.deepStrictEqual(flags(), [["access", false, false]]);
""")

    def test_told_the_round_does_not_ask_while_the_board_tells_and_a_told_change_marks_what_changed(self) -> None:
        self.run_js(r"""
let told = true; const full = Object.fromEntries(ALL.map((n) => [n, n === "tree" ? 0 : 5]));
const L = make({parts: full, told: () => told, now: () => now}); L.focus("overview", false); L.start(); await settle();
await advance(120000); assert.strictEqual(posts.length, 0);                    // told: nothing by the clock, however long it takes
L.told("stream"); await settle();                                              // only the file the chat link appends to changed
const asked = sent(); assert.deepStrictEqual(asked.slice(0, 1), ["trace"]); assert.ok(asked.every((x) => ["scripts", "runs", "trace"].includes(x)));
while (posts.some((p) => !p.done)) await answer("same");
assert.deepStrictEqual(sent().sort(), ["runs", "scripts", "trace"]);           // not the core, not the other parts
const before = posts.length; L.told("all"); await settle(); while (posts.some((p) => !p.done)) await answer("same");
assert.strictEqual(new Set(sent().slice(before)).size, ALL.length - 2);        // every held part but `core` (the page's pull asks it) and `tree` (never held)
told = false; const again = posts.length; await advance(30000); await settle();
assert.strictEqual(posts.length, again + 1);                                    // the stream is down: the round asks as before
""")

    def test_a_hidden_page_asks_nothing_and_looks_when_it_is_shown_again(self) -> None:
        self.run_js(r"""
let seen = true; const L = make({parts: heldParts({files: 2}), now: () => now, seen: () => seen}); L.focus("files", false); L.start(); await settle();
L.poll(); await settle(); while (posts.some((p) => !p.done)) await answer("same");
seen = false; await L.poll(); assert.strictEqual(posts.filter((p) => !p.done).length, 0);
seen = true; const n = posts.length; L.poll(); await settle();
assert.strictEqual(last().body.look, true);                                                                      // the first poll after it was hidden
""")

    def test_a_change_of_the_row_marks_everything_stale_and_asks_the_open_tabs_parts_first(self) -> None:
        self.run_js(r"""
let rowV = 1; const full = Object.fromEntries(ALL.map((n) => [n, n === "tree" ? 0 : 5]));
const L = make({parts: full, rowV: () => rowV}); L.focus("review", false); L.start(); await settle();
assert.strictEqual(posts.length, 0);                                   // everything is held: nothing to ask
L.check(); await settle(); assert.strictEqual(posts.length, 0);        // the same v: nothing
rowV = 2; L.check(); await settle();
const order = []; while (posts.some((p) => !p.done)) { order.push([last().body.part, last().body.have]); await answer("same"); }
assert.deepStrictEqual(order.map((o) => o[0]), ["review", "access", "trace", "changes", "files", "runs", "scripts", "docs", "test", "intake", "rounds"]);
assert.ok(order.every((o) => o[1] === 5));                             // asked with the held v: a part that did not change costs one short answer
rowV = 3; L.check(); await settle(); assert.strictEqual(last().body.part, "review");   // and again at the next change
""")

    def test_epoch_change_drops_the_held_versions_but_not_what_is_shown(self) -> None:
        self.run_js(r"""
let epoch = "e1"; const L = make({parts: heldParts({review: 7}), epoch: () => epoch}); L.env.target.review = {n: 1, passes: 1, rounds: []};
L.focus("review", false); L.start(); L.poll(); await settle(); await answer("same"); await answer("same");
epoch = "e2"; L.poll(); await settle(); await answer({name: "t1", docs_core: [], hints: {}, parts: {}}, 1);
assert.strictEqual(last().body.part, "review"); assert.strictEqual(last().body.have, 0);   // the board started again: its numbers start from 1
assert.strictEqual(L.loaded("review"), true); assert.strictEqual(L.env.target.review.n, 1);  // the old picture stays until the new one comes
await answer({review: {n: 2, passes: 0, rounds: []}}, 1); assert.strictEqual(L.env.target.review.n, 2); assert.strictEqual(L.version("review"), 1);
""")

    def test_every_30_seconds_one_held_part_is_asked_again(self) -> None:
        self.run_js(r"""
const L = make({parts: heldParts({access: 2, trace: 2, review: 2, changes: 2})}); L.focus("overview", false); L.start(); await settle();
assert.strictEqual(posts.length, 0);
await advance(30000); assert.deepStrictEqual(sent(), ["access"]); assert.strictEqual(last().body.have, 2); await answer("same");
await advance(30000); assert.deepStrictEqual(sent(), ["access", "trace"]); await answer("same");
await advance(5000); assert.strictEqual(posts.length, 2);              // not before the time
""")

    def test_merge_docs_core_covers_docs_tree_goes_into_trace_and_a_trace_keeps_its_tree(self) -> None:
        self.run_js(r"""
const L = make({parts: heldParts({docs: 0})}); const d = L.desk;
assert.deepStrictEqual(d.docs, [{name: "TASK.md", md: "core"}]);        // docs has not come: docs_core alone
L.focus("docs", false); L.start(); await settle();
assert.strictEqual(last().body.part, "docs");
await answer({docs: [{name: "TASK.md", md: "older"}, {name: "RCA.md", md: "r"}]}, 1);
assert.deepStrictEqual(d.docs, [{name: "TASK.md", md: "core"}, {name: "RCA.md", md: "r"}]);   // the core's TASK.md covers the one in docs
L.poll(); await settle(); await answer({name: "t1", docs_core: [{name: "TASK.md", md: "newer"}, {name: "PLAN.md", md: "p"}], hints: {}, parts: {}}, 2);
assert.deepStrictEqual(d.docs.map((x) => x.name + ":" + x.md), ["TASK.md:newer", "RCA.md:r", "PLAN.md:p"]);
await answer("same");                                                   // the docs ask of that poll
// tree and trace
L.focus("trace", false); await settle();
assert.strictEqual(last().body.part, "trace"); await answer({trace: {entries: [], cut: 0, sources: []}}, 2);
assert.strictEqual(last().body.part, "tree"); await answer({tree: {prompts: [1]}}, 1);
assert.deepStrictEqual(d.trace.tree, {prompts: [1]});
L.poll(); await settle();
while (posts.some((p) => !p.done)) { const part = last().body.part; await (part === "tree" ? answer("same") : part === "trace" ? answer({trace: {entries: [{n: 1}], cut: 0, sources: []}}, 9) : answer({name: "t1", docs_core: [], hints: {}, parts: {}}, 9)); }
assert.deepStrictEqual(d.trace.entries, [{n: 1}]); assert.deepStrictEqual(d.trace.tree, {prompts: [1]});   // trace has no tree: the held one stays
""")

    def test_a_key_that_leaves_the_core_goes_and_a_part_that_leaves_a_key_gets_its_placeholder_back(self) -> None:
        self.run_js(r"""
const L = make({target: Object.assign(placeholder(), {ask: {kind: "question"}})});
L.poll(); await settle(); await answer({name: "t1", kind: "dev", docs_core: [], hints: {}, parts: {}}, 2);
assert.ok(!("ask" in L.desk)); assert.strictEqual(L.desk.kind, "dev");
L.focus("changes", false); L.start(); await settle(); assert.strictEqual(last().body.part, "changes");
await answer({changes: {files: [1], deletes: [], unchanged_files: []}}, 1);   // no `commit` key: the placeholder's null
assert.strictEqual(L.desk.commit, null); assert.deepStrictEqual(L.desk.changes.files, [1]);
""")

    def test_errors_a_gone_task_stops_the_loader_and_a_failed_background_ask_waits_for_the_poll(self) -> None:
        self.run_js(r"""
const L = make(); L.focus("overview", false); L.start(); await settle();
const first = last(); first.done = true; first.no(Object.assign(new Error("boom"), {offline: true})); await settle();
assert.strictEqual(L.env.errors.length, 1); assert.strictEqual(posts.length, 1);   // a background ask that failed: told once, no more asked until the poll
const p = L.poll().catch((e) => e.message); await settle();
let core = posts.find((x) => !x.done); assert.strictEqual(core.body.part, "core"); core.done = true; core.no(Object.assign(new Error("gone"), {data: {gone: true}}));
assert.strictEqual(await p, "gone"); await settle();
const count = posts.length; await advance(60000); assert.strictEqual(posts.length, count);   // gone: nothing more
""")

    # ---- review 1 of delivery 2 ----
    def test_a_failed_background_part_is_skipped_for_30_seconds_and_the_next_one_comes(self) -> None:
        self.run_js(r"""
const L = make({now: () => now}); L.focus("overview", false); L.start(); await settle();
assert.strictEqual(last().body.part, "access"); const first = last(); first.done = true; first.no(new Error("broken builder")); await settle();
assert.strictEqual(posts.length, 1);                                                  // still: nothing more until the poll
const p = L.poll(); await settle(); await answer({}, 2); await p; await settle();
assert.strictEqual(last().body.part, "trace");                                        // access failed: the loader goes on with the next part, not access again
while (posts.some((x) => !x.done)) await answer({}, 1);
assert.deepStrictEqual(sent().filter((x) => x === "access"), ["access"]);
await advance(31000); const q = L.poll(); await settle(); while (posts.some((x) => !x.done)) await answer({}, 3); await q; await settle();
assert.strictEqual(sent().filter((x) => x === "access").length, 2);                   // later it is tried again
""")

    def test_a_click_on_the_tab_of_a_failed_part_asks_it_again_at_once(self) -> None:
        self.run_js(r"""
const L = make({now: () => now}); L.focus("review", false); L.start(); await settle();
assert.strictEqual(last().body.part, "review"); const first = last(); first.done = true; first.no(new Error("broken")); await settle();
L.focus("overview", false); await settle(); assert.strictEqual(posts.length, 1);              // blocked and resting: nothing asked
L.focus("review", false); await settle();                                                     // the click: asked again at once
assert.strictEqual(posts.length, 2); assert.strictEqual(last().body.part, "review");
""")

    # ---- review 2 of delivery 2 ----
    def test_a_part_the_open_tab_waits_for_that_fails_says_why_and_rests_for_30_seconds(self) -> None:
        self.run_js(r"""
const L = make({now: () => now}); L.focus("review", false); L.start(); await settle();
assert.strictEqual(L.failed("review", false), null);                                       // not here yet is not "failed"
const fail = async (part) => { const x = posts.find((y) => !y.done); assert.strictEqual(x.body.part, part); x.done = true; x.no(Object.assign(new Error("builder broke"), {data: {error: "builder broke"}})); await settle(); };
await fail("review");
assert.deepStrictEqual(L.failed("review", false), {part: "review", why: "builder broke"}); assert.deepStrictEqual(L.failedOf(["review"]), {part: "review", why: "builder broke"});
assert.strictEqual(L.failed("overview", false), null); assert.strictEqual(L.loading("review", false), true); assert.strictEqual(L.state().dead, false);
for (let round = 0; round < 3; round++) {                                                // the 3 s poll: the core, not the failing build again
  const p = L.poll(); await settle(); while (posts.some((y) => !y.done)) await answer({}, 2); await p; await settle();
}
assert.strictEqual(sent().filter((x) => x === "review").length, 1);
await advance(31000); const q = L.poll().catch(() => {}); await settle();                 // half a minute later it is tried again
while (posts.some((y) => !y.done)) { const x = posts.find((y) => !y.done); if (x.body.part === "review") await fail("review"); else await answer({}, 3); }
await q; assert.strictEqual(sent().filter((x) => x === "review").length, 2); assert.ok(L.failed("review", false));
L.focus("overview", false); L.focus("review", false); await settle();                      // a click on the tab: at once
assert.strictEqual(last().body.part, "review"); await answer({review: {n: 1, passes: 1, rounds: []}}, 9);
assert.strictEqual(L.failed("review", false), null); assert.strictEqual(L.loading("review", false), false);   // it came: the note is gone
""")

    def test_a_board_that_cannot_be_reached_is_not_a_failed_part(self) -> None:
        self.run_js(r"""
const L = make({now: () => now}); L.focus("review", false); L.start(); await settle();
const p = L.poll().catch((e) => e.offline); await settle();
while (posts.some((y) => !y.done)) { const x = posts.find((y) => !y.done); x.done = true; x.no(Object.assign(new Error("no board"), {offline: true})); await settle(); }
assert.strictEqual(await p, true); assert.strictEqual(L.failed("review", false), null);   // the stopped-board note is the poll's business, not a note in the tab
""")

    def test_a_builder_error_is_not_gone_and_a_dead_loader_never_leaves_a_waiter_hanging(self) -> None:
        self.run_js(r"""
const L = make(); L.focus("review", false); L.start(); await settle();
const p = L.poll().catch((e) => e.message); await settle();
while (posts.some((y) => !y.done)) { const x = posts.find((y) => !y.done); x.done = true; x.no(Object.assign(new Error("builder broke"), {data: {error: "builder broke"}})); await settle(); }
assert.strictEqual(await p, "builder broke"); assert.strictEqual(L.state().dead, false);   // 404 {error} without gone: not dead
const again = L.poll(); await settle(); await answer({}, 9); await answer({}, 9); await again;
const g = L.poll().catch((e) => e.message); await settle();
{ const x = posts.find((y) => !y.done); x.done = true; x.no(Object.assign(new Error("gone"), {data: {gone: true}})); } await settle();
assert.strictEqual(await g, "gone"); assert.strictEqual(L.state().dead, true);
const waits = [L.poll().catch((e) => e.message), L.poll().catch((e) => e.message)];       // after the end: they settle at once
assert.deepStrictEqual(await Promise.race([Promise.all(waits), new Promise((r) => setTimeout(() => r("hung"), 200))]), ["gone", "gone"]);
L.focus("trace", false); L.focus("overview", false); assert.strictEqual(L.dead(), true);
""")

    def test_poll_asks_nothing_while_nobody_looks(self) -> None:
        self.run_js(r"""
let looking = false; const L = make({seen: () => looking}); L.focus("overview", false); L.start();
await L.poll(); assert.strictEqual(posts.length, 0);                                  // settles, asks nothing
looking = true; const p = L.poll(); await settle(); assert.strictEqual(last().body.part, "core"); await answer({}, 2); await p;
""")

    def test_a_tab_that_goes_away_when_its_part_comes_makes_the_body_draw_again(self) -> None:
        self.desk_block(r"""
current = "scripts"; away.add("scripts");
api.partArrived("scripts", {forced: false});                                           // the new current (overview) does not read `scripts`
assert.strictEqual(api.current, "overview"); assert.deepStrictEqual(drawn, [[true, false]]);   // the body is drawn, not only the strip
""")

    def test_an_earlier_round_that_waits_for_rounds_draws_the_body_when_it_comes_and_when_it_does_not_fit(self) -> None:
        self.desk_block(r"""
route = ["#r1/plan", "1"]; current = "plan";
api.setRouteWait(true); api.desk.rounds = []; api.partArrived("rounds", {forced: false});   // the round is not in the list: back to the current round, the Loading line goes
assert.strictEqual(api.state().routeWait, false); assert.deepStrictEqual(drawn.pop(), [true, false]);
api.setRouteWait(true); api.desk.rounds = [{round: 1}]; api.partArrived("rounds", {forced: false});
assert.strictEqual(api.state().routeWait, false); assert.ok(api.desk.past); assert.deepStrictEqual(drawn.pop(), [true, false]);
""")

    def test_when_rounds_fails_the_page_falls_back_to_the_current_round_and_does_not_stick(self) -> None:
        self.desk_block(r"""
current = "plan"; api.setRouteWait(true); const L = api.loader; L.focus("plan", true); L.start(); await settle();
assert.strictEqual(last().body.part, "rounds");
const x = last(); x.done = true; x.no(new Error("no rounds")); await settle();
assert.strictEqual(api.state().routeWait, false); assert.deepStrictEqual(drawn.pop(), [true, false]);   // asked again as the open tab's own parts: the draw focuses the loader on the tab
L.focus("review", false); await settle(); assert.strictEqual(last().body.part, "review");
""")
        text = source("desk.js")
        self.assertIn("if (loader && !desk.past && (routeWait || loader.loading(current))) return loadingBody();", text)  # the Loading line while rounds is awaited

    def test_a_page_that_cannot_recover_loads_itself_again_when_shown_after_a_park(self) -> None:
        self.desk_block(r"""
api.reshownPage(); await settle(); assert.strictEqual(reloads.length, 0); assert.strictEqual(posts.filter((p) => !p.done)[0].body.part, "core");   // healthy: asks for parts
for (const p of posts.filter((y) => !y.done)) { p.done = true; p.ok({same: true}); } await settle();
ui.gone = true; api.reshownPage(); assert.strictEqual(reloads.length, 1); ui.gone = false;                              // archived or removed
api.setPoller({stopped: () => false}); api.reshownPage(); assert.strictEqual(reloads.length, 1);
api.setPoller({stopped: () => true}); api.reshownPage(); assert.strictEqual(reloads.length, 2);                          // its poll stopped after three offline misses
api.setPoller(null); const L = api.loader; const p = L.poll().catch(() => 0); await settle();
for (const y of posts.filter((q) => !q.done)) { y.done = true; y.no(Object.assign(new Error("gone"), {data: {gone: true}})); } await p; await settle();
api.reshownPage(); assert.strictEqual(reloads.length, 3);                                                                // its loader is dead
""")

    def test_a_hidden_or_parked_page_does_not_pull_and_the_pollevery_handle_says_when_it_stopped(self) -> None:
        self.desk_block(r"""
api.pullIfSeen(); assert.strictEqual(pulled.length, 1);
looks.hidden = true; assert.strictEqual(api.pullIfSeen(), null); assert.strictEqual(pulled.length, 1);               // the frame is hidden or parked
looks.hidden = false; document.hidden = true; assert.strictEqual(api.pullIfSeen(), null); assert.strictEqual(pulled.length, 1);
""")
        text = source("desk.js")
        self.assertIn("if (!SERVE.busy() && !typing()) pullIfSeen();", text)  # the STORE.watch handler
        self.assertIn("startingNow() && !SERVE.busy() && !typing()) pullIfSeen();", text)  # the 1.5 s timer
        common = source("common.js")
        self.assertIn("return {stopped: () => stopped};", common)
        self.assertLess(common.index("stopped = true;"), common.index("stopped: () => stopped"))
        self.assertIn("poller = pollEvery(", text)

    def test_what_a_tab_needs_and_reads(self) -> None:
        self.run_js(r"""
const need = (t) => PARTS.needs(t, false);
assert.deepStrictEqual(["live", "overview", "req", "plan", "todo", "history", "intake", "changes", "scripts", "test", "rca", "design", "log", "docs", "evidence", "review", "trace", "files"].map(need),
  [["trace"], [], [], [], [], [], ["intake"], ["changes"], ["scripts", "files"], ["test"], ["docs"], ["docs"], ["docs"], ["docs"], ["runs"], ["review"], ["trace", "tree"], ["files", "changes"]]);
assert.deepStrictEqual(PARTS.needs("plan", true), ["rounds"]);                       // an earlier round is drawn from `rounds`
assert.deepStrictEqual(PARTS.blocking("live", false), []);                          // the Live tab does not wait
assert.deepStrictEqual(PARTS.blocking("trace", false), ["trace", "tree"]);
assert.strictEqual(PARTS.reads("overview", false, "core"), true);                   // the core is read by every tab
assert.strictEqual(PARTS.reads("overview", false, "intake"), false);                // a part the tab does not read does not redraw its body
assert.strictEqual(PARTS.reads("review", false, "review"), true); assert.strictEqual(PARTS.reads("review", false, "test"), false);
assert.strictEqual(PARTS.reads("files", false, "changes"), true);
assert.strictEqual(PARTS.reads("overview", false, "runs"), true);                   // a document shows evidence chips
assert.strictEqual(PARTS.reads("trace", false, "tree"), true); assert.strictEqual(PARTS.reads("trace", true, "trace"), false);
assert.deepStrictEqual(PARTS.overlay([{name: "a", v: 1}], [{name: "a", v: 2}, {name: "b", v: 3}]), [{name: "a", v: 2}, {name: "b", v: 3}]);
""")

    # ---- desk.js ----
    def desk_block(self, body: str, *, hub: bool = True, parts: bool = True) -> None:
        text = source("desk.js")
        a = text.index("  // 1.9.x parts: begin")
        block = text[a:text.index("  // 1.9.x parts: end", a)]
        code = (
            "const DATA = {core: " + ("'hub'" if hub else "'classic'") + ", serve: {refresh: 3}, desk: " + ("Object.assign(placeholder(), {parts: placeholder().parts})" if parts else "Object.assign(placeholder(), {parts: undefined})") + "};\n"
            "let full = DATA.desk, desk = full, current = 'overview', route = null; const asked = '', tabs = [], saved = false, ui = {foot: null, gone: false};\n"
            "const store = {on: () => true, get: () => ({name: 't1', v: 1}), epoch: () => 'e1'}; const STORE = store;\n"
            "let busy = false, typed = false; const SERVE = {post, busy: () => busy}; const drawn = [], shell = [], drafts = {stale: false};\n"
            "global.document = {hidden: false, activeElement: null, querySelectorAll: () => []};\n"
            "const looks = {hidden: false}, pulled = [], reloads = [], pull = () => { pulled.push(1); return Promise.resolve(); }; global.location = {reload: () => reloads.push(1)};\n"
            "const unseen = () => looks.hidden, pastView = (f, n) => Object.assign({}, f, {past: {round: n}}), SHELL = {vs: (x) => shell.push(x)};\n"
            "const away = new Set(), visible = (tab) => !away.has(tab), firstTab = () => 'overview', draw = (keep, chrome) => drawn.push([keep, Boolean(chrome)]), pullFailed = (e) => { throw e; };\n"
            "const FACES = {stampWords: () => \"\"}, when = (s) => String(s), t = (k, v) => k + JSON.stringify(v || {}), h = (tag, a, ...k) => ({tag, a, k}), spinner = () => ({spin: true}), clock = (s) => String(s);\n"
            "const api = (function () {\n" + block + "\n"
            "  return {loader, partArrived, partSame, flushLate, pullParts, pullIfSeen, reshownPage, setPoller: (v) => { poller = v; }, setRouteWait: (v) => { routeWait = v; }, footText, hubWait, setFoot, loadingBody, state: () => ({checking, late, checkedAt, routeWait}), get desk() { return desk; }, get current() { return current; }, setChecking: (v) => { checking = v; }, type: (v) => { document.activeElement = v ? {tagName: 'TEXTAREA'} : null; }};\n"
            "})();\n" + body + "\nif (api.loader) api.loader.stop();\n"
        )
        self.run_js(code)

    def test_desk_makes_a_loader_only_in_hub_mode_with_parts(self) -> None:
        for hub, parts in ((False, True), (True, False)):
            self.desk_block("assert.strictEqual(api.loader, null); assert.strictEqual(api.hubWait('review'), undefined);\n"
                            "assert.strictEqual(api.footText('2026-01-01T00:00:00Z'), 'desk.footer{\"as_of\":\"2026-01-01T00:00:00Z\"}');   // the classic footer, as before\n"
                            "assert.strictEqual(posts.length, 0);\n", hub=hub, parts=parts)
        self.desk_block("assert.ok(api.loader); assert.deepStrictEqual(api.desk.docs, api.desk.docs_core);\n"
                        "assert.strictEqual(api.hubWait('review'), true); assert.strictEqual(api.hubWait('scripts'), false); assert.strictEqual(api.hubWait('changes'), undefined);   // the hint, then the page decides\n"
                        "assert.strictEqual(api.hubWait('overview'), undefined);\n")

    def test_a_part_that_the_open_tab_does_not_read_draws_the_header_and_the_strip_only(self) -> None:
        self.desk_block(r"""
const arrive = (part, forced) => api.partArrived(part, {forced, v: 2});
current = "review"; arrive("review", false); arrive("test", false); arrive("core", false); arrive("runs", false);
assert.deepStrictEqual(drawn, [[true, false], [true, true], [true, false], [true, false]]);   // review reads review, not test; the core is read by all; a review shows place links, so `runs` too
assert.strictEqual(drafts.stale, true); assert.strictEqual(shell.length, 1);
drawn.length = 0; current = "intake"; arrive("access", false); arrive("intake", false); assert.deepStrictEqual(drawn, [[true, true], [true, false]]);
""")

    def test_arrivals_wait_while_a_dialog_is_open_or_the_person_types_unless_a_pull_asked(self) -> None:
        self.desk_block(r"""
current = "review";
busy = true; api.partArrived("review", {forced: false}); api.partArrived("test", {forced: false}); assert.strictEqual(drawn.length, 0);   // a dialog is open
api.flushLate(); assert.strictEqual(drawn.length, 0);
busy = false; api.type(true); api.flushLate(); assert.strictEqual(drawn.length, 0);                                                      // the person types
api.type(false); api.flushLate(); assert.deepStrictEqual(drawn, [[true, false]]);                                                      // one drawing for both, with the body (review was read)
api.flushLate(); assert.strictEqual(drawn.length, 1);
api.type(true); api.partArrived("review", {forced: true}); assert.strictEqual(drawn.length, 2);                                         // a pull draws as the poll always did
""")

    def test_a_field_with_the_focus_does_not_hold_a_drawing_when_the_window_has_none_or_for_long(self) -> None:
        """1.9.48 (work PC): an input keeps the focus after the person went to another window; the card that needed them was drawn only after a reload."""
        self.desk_block(r"""
current = "review"; let now = 1000; const realNow = Date.now; Date.now = () => now;
api.type(true); document.hasFocus = () => false; api.partArrived("review", {forced: false}); assert.strictEqual(drawn.length, 1);   // the window has no focus: drawn
document.hasFocus = () => true; api.partArrived("review", {forced: false}); assert.strictEqual(drawn.length, 1);                    // the person types here: it waits
now += 5000; api.flushLate(); assert.strictEqual(drawn.length, 1);
now += 16000; api.flushLate(); assert.strictEqual(drawn.length, 2);                                                               // not for longer than TYPING_CAP
api.partArrived("review", {forced: false}); assert.strictEqual(drawn.length, 2);                                                   // then it may wait again
Date.now = realNow;
""")
        text = source("desk.js")
        draw = text[text.index("  function draw(keepScroll, chromeOnly) {"):text.index("    scrollToMark();", text.index("  function draw(keepScroll, chromeOnly) {"))]
        self.assertIn('again.dispatchEvent(new Event("input", {bubbles: true}))', draw, "the text typed is put back into the new field, and the page's copy follows")
        self.assertIn("const typing = typingNow;", text, "the second check is the same one")

    def test_the_tab_of_a_part_that_failed_shows_the_reason_where_the_spinner_was(self) -> None:
        self.desk_block(r"""
const L = api.loader; current = "review"; L.focus("review", false); L.start(); await settle();
assert.deepStrictEqual(api.loadingBody().a.class, "tk-loading");                            // waiting: the spinner line
const x = posts.find((y) => !y.done); x.done = true; x.no(Object.assign(new Error("builder broke"), {data: {error: "builder broke"}})); await settle();
assert.deepStrictEqual(drawn.pop(), [true, false]);                                         // drawn again, with the body
const note = api.loadingBody(); assert.ok(note.a.class.includes("hint bad")); assert.strictEqual(note.a.role, "alert");
assert.deepStrictEqual(note.k, ['desk.part.failed{"why":"builder broke"}']);
busy = true; drawn.length = 0; L.focus("overview", false); L.focus("review", false); await settle();
{ const y = posts.find((z) => !z.done); y.done = true; y.no(new Error("again")); } await settle();
assert.strictEqual(drawn.length, 0); assert.deepStrictEqual(api.state().late, {body: true});   // a dialog is open: the drawing waits
""")
        text = source("desk.js")
        info = text[text.index("  function tabInfo(tab) {"):text.index('    if (tab === "req") return {name, bang:')]
        self.assertIn("loader.failedOf(PARTS.strip(tab))", info)  # the strip: a mark with the reason, not a spinner for ever
        self.assertIn('bangTip: t("desk.part.failed", {why: failed.why})', info)

    def test_the_row_of_rounds_stands_before_rounds_came_and_a_click_on_an_earlier_one_waits(self) -> None:
        text = source("desk.js")
        block = text[text.index("  function roundNumbers() {"):text.index("  // On an earlier round:")]
        self.run_js(
            "let loaded = false, routeWait = false, wantRound = 0, wantTab = '', current = 'plan';\n"
            "const PAST_TABS = ['req', 'plan', 'changes', 'review', 'history', 'files'], visible = (tab) => tab !== 'req';\n"
            "const full = {round: 3, rounds: []}; let desk = full; const loader = {loaded: () => loaded}, drawn = [], shown = [];\n"
            "const draw = (keep) => drawn.push(keep), showRound = (n, tab) => shown.push([n, tab]);\n"
            "const h = (tag, a, ...k) => ({tag, a, k: k.flat(), on: {}, addEventListener(what, fn) { this.on[what] = fn; }}), t = (k, v) => k + ':' + v.round;\n"
            + block + "\n"
            "let row = roundSwitch();\n"
            "assert.deepStrictEqual(row.k.map((b) => b.k[0]), ['desk.round.pick:1', 'desk.round.pick:2', 'desk.round.pick.current:3']);   // from the core alone: the row is there at once\n"
            "assert.deepStrictEqual(row.k.map((b) => b.a.class.includes(' on')), [false, false, true]);\n"
            "row.k[0].on.click(); assert.strictEqual(routeWait, true); assert.strictEqual(wantRound, 1); assert.strictEqual(wantTab, 'plan');\n"
            "assert.deepStrictEqual(drawn, [false]); assert.strictEqual(shown.length, 0);                    // Loading, and `rounds` is asked for first (draw focuses the loader)\n"
            "row = roundSwitch(); assert.deepStrictEqual(row.k.map((b) => b.a.class.includes(' on')), [true, false, false]);   // the one waited for is marked\n"
            "row.k[2].on.click(); assert.strictEqual(routeWait, false); assert.strictEqual(wantRound, 0); assert.deepStrictEqual(shown, [[3, 'plan']]);   // back to the current round: no more waiting\n"
            "loaded = true; full.rounds = [{round: 1}, {round: 2}]; row = roundSwitch(); row.k[1].on.click();\n"
            "assert.deepStrictEqual(shown.pop(), [2, 'plan']); assert.strictEqual(routeWait, false);         // `rounds` is here: shown at once, as before\n"
            "full.rounds = []; assert.strictEqual(roundSwitch(), null);                                      // it came and there is none: no row\n"
            "full.round = 1; loaded = false; assert.strictEqual(roundSwitch(), null);                        // a task in its first round never has the row\n"
            "full.round = 3; current = 'live'; drawn.length = 0; roundSwitch().k[1].on.click();\n"
            "assert.strictEqual(current, 'plan'); assert.strictEqual(wantTab, ''); assert.strictEqual(wantRound, 2); assert.deepStrictEqual(drawn, [false]);   // from Live: the wait shows on the first tab a round has that is there\n"
        )
        self.assertIn("ui.rounds.set(JSON.stringify([roundNumbers(), desk.past && desk.past.round, routeWait && wantRound])", text)  # the key is the numbers, never the rounds themselves

    def test_reshown_footer_says_checking_then_goes_back(self) -> None:
        self.desk_block(r"""
const L = api.loader; L.focus("review", false); L.start(); await settle(); while (posts.some((p) => !p.done)) await answer({}, 1);
api.partSame("core"); const before = api.state().checkedAt; assert.ok(before);
api.setChecking(true); assert.strictEqual(api.footText(before), 'desk.footer.checking{"as_of":"' + before + '"}');     // "as of <last check> - checking"
let ended = false; const p = api.pullParts().then(() => { ended = true; }); await settle();
assert.deepStrictEqual(posts.filter((x) => !x.done).map((x) => x.body.part), ["core"]);                                  // the core first, then the open tab's parts
await answer({v: 2, value: {name: "t1", docs_core: [], hints: {}, parts: {}, waited_s: 1}}, 2); assert.deepStrictEqual(drawn.pop(), [true, false]);
await answer({}, 5); await p; assert.strictEqual(ended, true);
api.setChecking(false); assert.strictEqual(api.footText(before), 'desk.footer{"as_of":"' + before + '"}');
""")

    def test_the_tab_loading_state_the_body_and_no_poll_of_its_own(self) -> None:
        text = source("desk.js")
        pull = text[text.index("  function pull() {"):text.index("  function pullFailed")]
        self.assertNotIn("/api/desk", pull)  # 1.9: no whole-desk poll; the page asks for parts
        for loader, want in (("null", 0), ("{}", 1)):
            code = (
                "const loader = " + loader + ", SERVE = {post(path, body) { posts.push({path, body}); return new Promise(() => {}); }};\n"
                "let pulledAt = 0, ran = 0; const pullParts = () => { ran += 1; return Promise.resolve(); }, pullFailed = () => {};\n"
                "const pull = (function () {\n" + pull + "\n return pull; })();\n"
                "pull(); assert.strictEqual(posts.length, 0); assert.strictEqual(ran, " + str(want) + ");\n"
            )
            self.run_js(code)
        # the same word is a request for parts, never /api/desk
        self.assertIn("function pullParts() {", text)
        self.assertNotIn("/api/desk", text[text.index("  function pullParts() {"):text.index("  // 1.9.x parts: end")])

    # ---- the page ----
    def test_the_scripts_and_the_texts(self) -> None:
        source_py = (WEB.parent / "taskhtml.py").read_text(encoding="utf-8")
        found = re.findall(r'\[("common.js".*?"desk.js")\]', source_py)
        served = [item for item in found if '"parts.js"' in item]
        self.assertEqual(len(served), 1)  # the served task page only: a saved copy has no server and no store
        names = re.findall(r'"([\w.]+\.js)"', served[0])
        self.assertLess(names.index("store.js"), names.index("parts.js"))
        self.assertLess(names.index("actions.js"), names.index("parts.js"))
        self.assertLess(names.index("parts.js"), names.index("desk.js"))
        self.assertIn("desk.js", [item for item in found if '"parts.js"' not in item][0])
        for lang in ("en", "zh"):
            messages = json.loads((CORE / f"messages.{lang}.json").read_text(encoding="utf-8"))
            self.assertIn("{as_of}", messages["desk.footer.checking"])
            self.assertTrue(messages["desk.loading"])
            self.assertIn("{why}", messages["desk.part.failed"])
        self.assertIn("checking", json.loads((CORE / "messages.en.json").read_text(encoding="utf-8"))["desk.footer.checking"])
        css = source("desk.css")
        for rule in (".tk-n-wait", ".tk-loading", ".tk-keep"):
            self.assertIn(rule, css)


if __name__ == "__main__":
    unittest.main()
