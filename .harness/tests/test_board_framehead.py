"""The waiting overlay of a task frame shows the task's name and state (1.9.x): web/taskframes.js, `<p>-wait`.
taskframes.js is run in node with a small fake DOM, a fake STORE and the page's own helpers as fakes (h, t, spinner, shownName, stateTag).
Covered only by reading: that stateTag is the List's own drawing (common.js); here a fake stands in, and a test shows the overlay calls `stateTag` and `shownName`, not a drawing of its own."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import support  # noqa: F401 - the engine on sys.path

WEB = Path(__file__).resolve().parents[1] / "engine" / "modules" / "task" / "web"
NODE = shutil.which("node")

PRELUDE = r"""
const assert = require("assert");
function mk(tag, attrs) {
  const n = {tag, attrs: attrs || {}, children: [], parent: null, text: "", listeners: {}, hidden: false, className: (attrs && attrs.class) || "",
    classList: {add() {}, remove() {}, toggle() {}},
    setAttribute() {}, scrollIntoView() {},
    addEventListener(type, fn) { n.listeners[type] = fn; },
    append(...kids) { for (const k of kids) { if (k && typeof k === "object") { k.parent = n; n.children.push(k); } else n.text += String(k); } },
    prepend(k) { k.parent = n; n.children.unshift(k); },
    remove() { if (n.parent) n.parent.children = n.parent.children.filter((c) => c !== n); n.parent = null; },
    replaceWith(k) { const i = n.parent.children.indexOf(n); k.parent = n.parent; n.parent.children[i] = k; n.parent = null; },
    querySelector(sel) { const c = sel.slice(1); for (const k of n.children) { if (k.className.split(" ").includes(c)) return k; const d = k.querySelector(sel); if (d) return d; } return null; }};
  return n;
}
const h = (tag, attrs, ...kids) => { const n = mk(tag, attrs); n.append(...kids.flat()); return n; };
const everything = (n) => n.text + n.children.map(everything).join("|");
const t = (key) => key;
const spinner = () => h("span", {class: "spin"});
const shownName = (row) => String(row.title || row.name);
const stateTag = (row, live) => h("span", {class: "tag " + row.state, live: live}, "state:" + row.state);
function fakeStore(on, list) {
  const S = {_rows: list, watchers: []};
  S.on = () => on; S.get = (name) => S._rows.find((r) => r.name === name) || null; S.watch = (fn) => S.watchers.push(fn);
  S.ping = () => S.watchers.forEach((fn) => fn(S._rows));
  return S;
}
function make(store) {
  global.STORE = store;
  const tabs = h("div"), frames = h("div");
  const c = TASKFRAMES.create({tabs, frames, prefix: "tw"});
  return {c, tabs, frames, frame: (name) => frames.children.find((n) => n.tag === "iframe" && n.attrs["aria-label"] === name)};
}
"""

EXPORT = "\n;global.TASKFRAMES = TASKFRAMES;\n"


class FrameHeadTests(unittest.TestCase):
    PRELUDE = PRELUDE

    def run_js(self, body: str) -> None:
        if not NODE:
            self.skipTest("node is not installed")
        code = (WEB / "taskframes.js").read_text(encoding="utf-8").replace('"use strict";', "", 1)
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "check.js"
            file.write_text(self.PRELUDE + code + EXPORT + "\n(async () => {\n" + body + "\n})().then(() => console.log('ok'), (e) => { console.error(e); process.exit(1); });\n", encoding="utf-8")
            done = subprocess.run([NODE, str(file)], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)
        self.assertIn("ok", done.stdout)

    def test_store_off_is_the_plain_spinner(self) -> None:
        self.run_js("""
        const m = make(fakeStore(false, [{name: "a", state: "working"}]));
        m.c.open("a");
        const f = m.frame("a");
        assert.ok(f.wait);
        assert.deepStrictEqual(f.wait.children.map((n) => n.className), ["spin"]);
        assert.strictEqual(f.wait.querySelector(".tw-wait-h"), null);
        """)

    def test_store_on_shows_name_and_state_at_once(self) -> None:
        self.run_js("""
        const m = make(fakeStore(true, [{name: "a", title: "Fix the load", state: "working"}]));
        m.c.open("a");
        const f = m.frame("a");  // no load event yet
        const head = f.wait.querySelector(".tw-wait-h");
        assert.ok(head);
        const text = everything(head);
        assert.ok(text.includes("Fix the load") && text.includes("state:working"), text);
        assert.ok(head.children[1].className.includes("tag"));
        assert.strictEqual(head.children[1].attrs.live, true);
        assert.ok(f.wait.children.some((n) => n.className === "spin"));
        """)

    def test_a_row_change_changes_the_overlay_and_load_removes_it(self) -> None:
        self.run_js("""
        const S = fakeStore(true, [{name: "a", state: "working"}]);
        const m = make(S);
        m.c.open("a");
        const f = m.frame("a");
        S._rows[0] = {name: "a", state: "waiting"};
        S.ping();
        const text = everything(f.wait.querySelector(".tw-wait-h"));
        assert.ok(text.includes("state:waiting") && !text.includes("state:working"), text);
        const wait = f.wait;
        f.listeners.load();
        assert.strictEqual(f.wait, null);
        assert.strictEqual(wait.parent, null);
        assert.ok(!m.frames.children.includes(wait));
        S._rows[0] = {name: "a", state: "quiet"};
        S.ping();  // after the load nothing is drawn again
        assert.ok(everything(wait).includes("state:waiting"));
        """)

    def test_unknown_task_gets_the_plain_spinner_and_a_late_row_fills_it(self) -> None:
        self.run_js("""
        const S = fakeStore(true, [{name: "a", state: "quiet"}]);
        const m = make(S);
        m.c.open("zzz");
        const f = m.frame("zzz");
        assert.deepStrictEqual(f.wait.children.map((n) => n.className), ["spin"]);
        S._rows.push({name: "zzz", state: "working"});
        S.ping();
        assert.ok(f.wait.querySelector(".tw-wait-h"));
        S._rows.pop();
        S.ping();
        assert.deepStrictEqual(f.wait.children.map((n) => n.className), ["spin"]);
        """)

    def test_long_name_is_cut_off_by_class(self) -> None:
        self.run_js("""
        const long = "n".repeat(120);
        const m = make(fakeStore(true, [{name: long, state: "quiet"}]));
        m.c.open(long);
        const f = m.frame(long);
        const n = f.wait.querySelector(".tw-wait-n");
        assert.ok(n && n.text.length === 120);
        """)
        for css, prefix in (("taskwin.css", "tw"),):  # 1.9: the frames live only in the task window
            text = (WEB / css).read_text(encoding="utf-8")
            rule = next(line for line in text.splitlines() if line.startswith(f".{prefix}-wait-n{{"))
            for part in ("max-width:100%", "overflow:hidden", "text-overflow:ellipsis", "white-space:nowrap"):
                self.assertIn(part, rule)
            head = next(line for line in text.splitlines() if line.startswith(f".{prefix}-wait-h{{"))
            self.assertIn("max-width:min(100%,28em)", head)

    def test_the_overlay_reuses_the_lists_drawing(self) -> None:
        text = (WEB / "taskframes.js").read_text(encoding="utf-8")
        self.assertIn("stateTag(row, true)", text)
        self.assertIn("shownName(row)", text)
        self.assertIn("function stateTag(", (WEB / "common.js").read_text(encoding="utf-8"))
        self.assertIn(".tw-wait-h", (WEB / "taskwin.css").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
