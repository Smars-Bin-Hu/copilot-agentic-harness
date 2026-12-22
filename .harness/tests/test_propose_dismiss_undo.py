"""D3 (W3-13): Dismiss on a proposal waits 5 s as one quiet line "Dismissed · Undo" and then posts. Run in node with a fake DOM and a fake clock (setTimeout is stubbed, nothing waits)."""

from __future__ import annotations

import json
import shutil
import subprocess
import unittest
from pathlib import Path

import support  # noqa: F401 - puts the engine on the path

WEB = Path(__file__).resolve().parents[1] / "engine" / "modules" / "task" / "web"
CORE = Path(__file__).resolve().parents[1] / "engine" / "core"
NODE = shutil.which("node")

HEAD = r"""
class El {
  constructor(tag) { this.tag = tag; this.children = []; this.listeners = {}; this.parent = null; this.hidden = false; this.disabled = false; this.textContent = ""; }
  get isConnected() { let n = this; while (n.parent) n = n.parent; return n === root; }
  addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
  click() { for (const fn of this.listeners.click || []) fn(); }
  replaceChildren(...nodes) { this.children.forEach((c) => { c.parent = null; }); this.children = []; nodes.forEach((n) => this.append(n)); }
  append(n) { if (n && typeof n === "object") { n.parent = this; this.children.push(n); } }
  replaceWith(n) { const p = this.parent, i = p.children.indexOf(this); p.children[i] = n; n.parent = p; this.parent = null; }
  find(pred, out = []) { if (pred(this)) out.push(this); this.children.forEach((c) => c.find(pred, out)); return out; }
  text() { return this.textContent + this.children.map((c) => c.text()).join(""); }
}
const root = new El("root");
const MDLITE = {fill: (node, text) => { node.textContent = text; return node; }, line: (text) => [String(text || "")]};
const h = (tag, attrs, ...kids) => { const e = new El(tag); e.cls = (attrs && attrs.class) || ""; e.act = (attrs && attrs["data-act"]) || ""; kids.forEach((k) => { if (typeof k === "string") { const x = new El("#text"); x.textContent = k; e.append(x); } else e.append(k); }); return e; };
const t = (key) => key;
const posts = [];
const SERVE = {post: (path, body) => { posts.push([path, body]); return Promise.resolve({}); }, reasons: (m) => [h("p", null, m)]};
const timers = [];
let now = 0;
globalThis.setTimeout = (fn, ms) => { timers.push({fn, at: now + ms, live: true}); return timers.length; };
globalThis.clearTimeout = (id) => { if (timers[id - 1]) timers[id - 1].live = false; };
const tick = (ms) => { now += ms; timers.filter((x) => x.live && x.at <= now).forEach((x) => { x.live = false; x.fn(); }); };
const pagehide = [], visibility = [];
globalThis.addEventListener = (type, fn) => { if (type === "pagehide") pagehide.push(fn); };
globalThis.document = {hidden: false, addEventListener: (type, fn) => { if (type === "visibilitychange") visibility.push(fn); }};
const done = [];
"""

SETUP = r"""
const draw = (one) => PROPOSE.card(one, {task: "demo-task", done: (kind) => done.push([one.id, kind])});
const list = h("div");
const redraw = (ones) => { list.replaceChildren(...ones.map(draw)); };
const flush = () => new Promise((resolve) => setImmediate(resolve));
const dismissOf = (card) => card.find((n) => n.act === "propose-dismiss")[0];
const undoOf = (line) => line.find((n) => n.act === "propose-undo")[0];
root.append(list);
const A = {id: "p-a", name: "load-a", text: "first"}, B = {id: "p-b", name: "load-b", text: "second"};
"""

CARD = "tk-need strong tk-one tk-propose"


def run(body: str) -> dict:
    source = (WEB / "propose.js").read_text(encoding="utf-8")
    script = HEAD + source + "\n" + SETUP + "(async () => {\n" + body + "\n})().then((r) => console.log(JSON.stringify(r)));\n"
    return json.loads(subprocess.run([NODE, "-e", script], capture_output=True, text=True, check=True).stdout)


@unittest.skipUnless(NODE, "node is not installed")
class DismissUndoTests(unittest.TestCase):
    def test_dismiss_shows_the_quiet_line_and_posts_nothing_yet(self) -> None:
        found = run(r"""
redraw([A]);
dismissOf(list.children[0]).click();
return {posts: posts.length, line: list.children[0].text(), count: list.children.length};
""")
        self.assertEqual(found, {"posts": 0, "line": "desk.propose.dismissed · desk.propose.undo", "count": 1})

    def test_undo_within_the_wait_posts_nothing_and_brings_the_row_back(self) -> None:
        found = run(r"""
redraw([A]);
const card = list.children[0];
dismissOf(card).click();
tick(4000);
undoOf(list.children[0]).click();
tick(10000);
await flush();
return {posts: posts.length, same: list.children[0] === card, cls: list.children[0].cls, done: done.length, live: timers.filter((x) => x.live).length};
""")
        self.assertEqual(found, {"posts": 0, "same": True, "cls": CARD, "done": 0, "live": 0})

    def test_no_undo_posts_exactly_once_with_the_old_request(self) -> None:
        found = run(r"""
redraw([A]);
dismissOf(list.children[0]).click();
tick(4999);
const early = posts.length;
tick(1);
await flush();
tick(60000);
return {early, posts, done};
""")
        self.assertEqual(found["early"], 0)
        self.assertEqual(found["posts"], [["/api/propose/dismiss", {"task": "demo-task", "id": "p-a"}]])
        self.assertEqual(found["done"], [["p-a", "dismiss"]])

    def test_a_redraw_in_between_draws_the_quiet_line_and_still_posts_once(self) -> None:
        found = run(r"""
redraw([A]);
dismissOf(list.children[0]).click();
tick(2000);
redraw([A]);
const lines = list.children.map((c) => c.cls);
tick(2000);
redraw([A]);
const early = posts.length;
tick(1000);
await flush();
tick(20000);
return {lines, early, posts: posts.length};
""")
        self.assertEqual(found, {"lines": ["pr-quiet"], "early": 0, "posts": 1})

    def test_undo_after_a_redraw_restores_the_redrawn_row(self) -> None:
        found = run(r"""
redraw([A]);
dismissOf(list.children[0]).click();
redraw([A]);
undoOf(list.children[0]).click();
tick(10000);
await flush();
return {posts: posts.length, cls: list.children[0].cls, count: list.children.length};
""")
        self.assertEqual(found, {"posts": 0, "cls": CARD, "count": 1})

    def test_two_rows_dismissed_one_after_the_other_post_once_each(self) -> None:
        found = run(r"""
redraw([A, B]);
dismissOf(list.children[0]).click();
tick(3000);
dismissOf(list.children[1]).click();
tick(2000);
await flush();
const first = posts.map((p) => p[1].id);
tick(3000);
await flush();
tick(30000);
return {first, all: posts.map((p) => p[1].id)};
""")
        self.assertEqual(found, {"first": ["p-a"], "all": ["p-a", "p-b"]})

    def test_pagehide_posts_the_pending_at_once_and_not_again_later(self) -> None:
        found = run(r"""
redraw([A, B]);
dismissOf(list.children[0]).click();
dismissOf(list.children[1]).click();
pagehide.forEach((fn) => fn());
await flush();
const atOnce = posts.map((p) => p[1].id);
tick(60000);
visibility.forEach((fn) => fn());
pagehide.forEach((fn) => fn());
await flush();
return {atOnce, all: posts.length};
""")
        self.assertEqual(found, {"atOnce": ["p-a", "p-b"], "all": 2})

    def test_a_hidden_page_posts_the_pending_at_once(self) -> None:
        found = run(r"""
redraw([A]);
dismissOf(list.children[0]).click();
document.hidden = true;
visibility.forEach((fn) => fn());
await flush();
tick(60000);
return posts.map((p) => p[1].id);
""")
        self.assertEqual(found, ["p-a"])

    def test_the_buttons_of_super_swap_for_the_line_and_back(self) -> None:
        found = run(r"""
const said = h("div");
const [start, dismiss] = PROPOSE.buttons("demo-task", A, () => {}, said);
root.append(start, dismiss, said);
dismiss.click();
const during = {hidden: [start.hidden, dismiss.hidden], line: said.children.length, posts: posts.length};
undoOf(said).click();
tick(10000);
return {during, after: {hidden: [start.hidden, dismiss.hidden], line: said.children.length, posts: posts.length}};
""")
        self.assertEqual(found, {"during": {"hidden": [True, True], "line": 1, "posts": 0}, "after": {"hidden": [False, False], "line": 0, "posts": 0}})

    def test_a_refused_post_brings_the_row_back_with_the_reason(self) -> None:
        found = run(r"""
SERVE.post = () => Promise.reject(new Error("not ready"));
redraw([A]);
const card = list.children[0];
dismissOf(card).click();
tick(5000);
await flush();
return {same: list.children[0] === card, said: card.find((n) => n.cls === "bad pr-bad")[0].text()};
""")
        self.assertEqual(found, {"same": True, "said": "not ready"})


class WordsTests(unittest.TestCase):
    def test_both_languages_have_the_words(self) -> None:
        for name in ("messages.en.json", "messages.zh.json"):
            data = json.loads((CORE / name).read_text(encoding="utf-8"))
            self.assertIn("desk.propose.dismissed", data)
            self.assertIn("desk.propose.undo", data)


if __name__ == "__main__":
    unittest.main()
