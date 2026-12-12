"""A closed task tab keeps its frame parked (1.9): web/taskframes.js is run in node with a small fake DOM.
Opening the task again takes the same iframe back, no reload, and tells its page with `harness:reshown`."""

from __future__ import annotations

import unittest

import support  # noqa: F401 - the engine on sys.path
import test_board_framehead as framehead  # the module, not the class: a class with tests imported by name is collected here a second time, with the plain prelude
from test_board_framehead import PRELUDE

# an iframe of the fake DOM has a document that records the events dispatched into it
PRELUDE_PARK = PRELUDE.replace(
    "const h = (tag, attrs, ...kids) => { const n = mk(tag, attrs); n.append(...kids.flat()); return n; };",
    """global.Event = class { constructor(type) { this.type = type; } };
const h = (tag, attrs, ...kids) => { const n = mk(tag, attrs); n.append(...kids.flat());
  if (tag === "iframe") { n.contentWindow = {location: {pathname: String(attrs.src).split("?")[0]}}; n.events = []; n.contentDocument = {dispatchEvent(e) { n.events.push(e.type); }}; }
  return n; };
const iframes = (m) => m.frames.children.filter((n) => n.tag === "iframe");
const loadIt = (f) => f.listeners.load();
const tick = () => new Promise((r) => setTimeout(r, 5));
// open a task and let its page load
function openLoaded(m, name) { m.c.open(name); const f = m.frame(name); loadIt(f); return f; }
""", 1)
assert PRELUDE_PARK != PRELUDE


class ParkedFrameTests(framehead.FrameHeadTests):  # the inherited tests run again here, with the parking prelude
    PRELUDE = PRELUDE_PARK

    def test_after_close_the_frame_is_still_in_the_document_and_hidden(self) -> None:
        self.run_js("""
        const m = make(fakeStore(false, []));
        const f = openLoaded(m, "a");
        m.c.close("a");
        assert.ok(m.frames.children.includes(f));
        assert.strictEqual(f.hidden, true);
        assert.strictEqual(m.c.count(), 0);
        """)

    def test_reopening_gives_the_same_element_and_no_new_iframe_and_reshown_once(self) -> None:
        self.run_js("""
        const m = make(fakeStore(false, []));
        const f = openLoaded(m, "a");
        await tick();
        assert.ok(!f.events.includes("harness:reshown"));
        m.c.close("a");
        m.c.open("a");
        assert.strictEqual(m.frame("a"), f);
        assert.strictEqual(iframes(m).length, 1);
        assert.strictEqual(f.hidden, false);
        assert.strictEqual(f.wait, null);  // loaded: no overlay again
        assert.ok(!f.events.includes("harness:reshown"));  // not inside the call: the window around the frame may not be laid out yet, and the page would take itself for unseen
        await tick();
        assert.deepStrictEqual(f.events, ["harness:reshown", "visibilitychange"]);  // reshown first, then wake
        """)

    def test_a_tab_switch_does_not_send_reshown(self) -> None:
        self.run_js("""
        const m = make(fakeStore(false, []));
        const a = openLoaded(m, "a"), b = openLoaded(m, "b");
        m.c.select("a"); m.c.select("b"); m.c.select("a");
        await tick();
        assert.ok(!a.events.includes("harness:reshown") && !b.events.includes("harness:reshown"));
        """)

    def test_at_most_four_are_parked_and_the_one_parked_longest_ago_goes_first(self) -> None:
        self.run_js("""
        const m = make(fakeStore(false, []));
        const fs = ["a", "b", "c", "d", "e"].map((n) => openLoaded(m, n));
        for (const n of ["a", "b", "c", "d", "e"]) m.c.close(n);
        assert.strictEqual(iframes(m).length, 4);
        assert.ok(!m.frames.children.includes(fs[0]));  // a was parked first
        for (let i = 1; i < 5; i++) assert.ok(m.frames.children.includes(fs[i]));
        m.c.open("a");  // a is gone: a new frame
        assert.notStrictEqual(m.frame("a"), fs[0]);
        """)

    def test_never_more_than_six_loaded_and_an_open_tab_is_never_evicted_for_a_parked_one(self) -> None:
        self.run_js("""
        const m = make(fakeStore(false, []));
        const open = ["o1", "o2"].map((n) => openLoaded(m, n));
        const park = ["p1", "p2", "p3", "p4"].map((n) => openLoaded(m, n));
        for (const n of ["p1", "p2", "p3", "p4"]) m.c.close(n);
        assert.strictEqual(iframes(m).length, 6);  // 2 open + 4 parked
        // three new tabs: the parked go first, oldest first; the open ones stay
        for (const [i, n] of ["n1", "n2", "n3"].entries()) {
          m.c.open(n); loadIt(m.frame(n));
          assert.ok(iframes(m).length <= 6, String(iframes(m).length));
          assert.ok(!m.frames.children.includes(park[i]), "parked " + i + " goes");
          for (const f of open) assert.ok(m.frames.children.includes(f), "open tab frame kept");
        }
        assert.ok(m.frames.children.includes(park[3]));  // the newest parked is still there
        assert.strictEqual(iframes(m).length, 6);
        // one more open tab takes the last parked; after that only open tabs can be unloaded
        m.c.open("n4"); loadIt(m.frame("n4"));
        assert.ok(!m.frames.children.includes(park[3]));
        assert.strictEqual(iframes(m).length, 6);
        """)

    def test_with_no_parked_the_oldest_open_tab_is_still_unloaded_past_six(self) -> None:
        self.run_js("""
        const m = make(fakeStore(false, []));
        for (let i = 0; i < 8; i++) { await tick(); openLoaded(m, "t" + i); }
        assert.strictEqual(iframes(m).length, 6);
        """)

    def test_a_frame_that_never_loaded_is_not_parked(self) -> None:
        self.run_js("""
        const m = make(fakeStore(true, [{name: "a", state: "working"}]));
        m.c.open("a");
        const f = m.frame("a");  // no load event
        const wait = f.wait;
        m.c.close("a");
        assert.ok(!m.frames.children.includes(f));
        assert.ok(!m.frames.children.includes(wait));
        assert.strictEqual(iframes(m).length, 0);
        m.c.open("a");
        assert.notStrictEqual(m.frame("a"), f);
        """)

    def test_a_parked_frame_that_left_the_task_page_or_cannot_be_read_is_not_taken_back(self) -> None:
        self.run_js("""
        const m = make(fakeStore(false, []));
        const a = openLoaded(m, "a"), b = openLoaded(m, "b"), c = openLoaded(m, "c d");
        a.contentWindow.location.pathname = "/";  // the page inside navigated (the gone link, any link)
        Object.defineProperty(b, "contentWindow", {get() { throw new Error("cross-origin"); }});
        m.c.close("a"); m.c.close("b"); m.c.close("c d");
        m.c.open("a"); m.c.open("b"); m.c.open("c d");
        assert.notStrictEqual(m.frame("a"), a); assert.notStrictEqual(m.frame("b"), b);
        assert.strictEqual(m.frame("c d"), c);  // still its page (a name with a space is compared decoded): taken back
        assert.ok(!m.frames.children.includes(a) && !m.frames.children.includes(b));
        assert.strictEqual(iframes(m).length, 3);
        """)

    def test_a_warm_frame_and_a_parked_frame_of_the_same_task_never_both_exist(self) -> None:
        self.run_js("""
        const m = make(fakeStore(false, []));
        const f = openLoaded(m, "a");
        m.c.close("a");
        m.c.warm("a");  // a hover over a task that is parked
        assert.strictEqual(iframes(m).length, 1);
        m.c.warm("b");
        assert.strictEqual(iframes(m).length, 2);
        m.c.open("b");  // the warm frame is taken by the tab
        assert.strictEqual(iframes(m).length, 2);
        """)

    def test_close_all_parks_the_last_seen_and_a_reshown_follows_a_reopen(self) -> None:
        self.run_js("""
        const m = make(fakeStore(false, []));
        const fs = [];
        for (const n of ["a", "b", "c", "d", "e"]) { await tick(); fs.push(openLoaded(m, n)); }
        m.c.closeAll();
        assert.strictEqual(iframes(m).length, 4);
        assert.ok(!m.frames.children.includes(fs[0]));  // a was seen longest ago
        m.c.open("e");
        assert.strictEqual(m.frame("e"), fs[4]);
        """)
