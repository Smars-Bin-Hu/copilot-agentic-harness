"""The Help window (1.9.8), page side: the conversations kept in the browser (cap, order, reload, a full browser), the wiring in dock.js and taskhtml, nothing running at rest, the words in both languages."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

import support  # noqa: F401 - the engine on sys.path

from modules.task import taskhtml

ENGINE = Path(__file__).resolve().parents[1] / "engine"
WEB = ENGINE / "modules" / "task" / "web"
NODE = shutil.which("node")
HELP = (WEB / "help.js").read_text(encoding="utf-8")


def between(text: str, start: str, end: str) -> str:
    return text[text.index(start):text.index(end, text.index(start))]


def run_node(script: str) -> subprocess.CompletedProcess:
    return subprocess.run([NODE, "-e", script], capture_output=True, text=True, timeout=60)


STORE = between(HELP, "  const KEY = ", "  let store = null;")
PRE = r"""
const assert = require("assert");
class Storage { constructor(limit) { this.map = {}; this.limit = limit || Infinity; } getItem(k) { return k in this.map ? this.map[k] : null; }
  setItem(k, v) { if (v.length > this.limit) throw new Error("quota"); this.map[k] = v; } }
""" + STORE + r"""
const text = (q, n) => ({q, at: 1, items: [{id: "a", k: "text", blocks: Array.from({length: n || 1}, (x, i) => ({t: "p", spans: [{t: "text", v: "word ".repeat(40) + i}]}))}], follow: false});
const conv = (id, q, n) => ({id, at: 0, title: q, chat: {session: "ahp-session:/" + id, chat: "ahp-chat:/" + id}, ex: [text(q, n)]});
"""


@unittest.skipUnless(NODE, "node is not installed")
class StoreTests(unittest.TestCase):
    def test_newest_first_the_same_conversation_replaces_itself_and_only_ten_are_kept(self) -> None:
        done = run_node(PRE + r"""
let tick = 0;
const storage = new Storage(), store = makeStore(storage, () => ++tick);
for (let n = 1; n <= 12; n++) store.put(conv("c" + n, "question " + n));
assert.deepStrictEqual(store.read().map((c) => c.id), ["c12", "c11", "c10", "c9", "c8", "c7", "c6", "c5", "c4", "c3"]);  // the oldest two are dropped
store.put(conv("c5", "question 5 again"));
assert.deepStrictEqual(store.read().map((c) => c.id).slice(0, 3), ["c5", "c12", "c11"]);
assert.strictEqual(store.read().length, 10);
assert.strictEqual(store.read()[0].title, "question 5 again");
assert.ok(store.read()[0].at > store.read()[1].at);
""")
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_a_reload_gives_the_same_conversations_back_with_their_chat_ids(self) -> None:
        done = run_node(PRE + r"""
const storage = new Storage();
makeStore(storage).put(conv("a", "first")); makeStore(storage).put(conv("b", "second"));
const again = makeStore(storage).read();  // a new page, the same browser
assert.deepStrictEqual(again.map((c) => c.id), ["b", "a"]);
assert.deepStrictEqual(again[1].chat, {session: "ahp-session:/a", chat: "ahp-chat:/a"});
assert.strictEqual(again[1].ex[0].q, "first");
""")
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_a_conversation_over_the_cap_loses_its_oldest_exchanges_and_keeps_the_newest_question(self) -> None:
        done = run_node(PRE + r"""
const store = makeStore(new Storage());
const big = conv("big", "q0", 60);
for (let n = 1; n < 6; n++) big.ex.push(text("q" + n, 60));
store.put(big);
const kept = store.read()[0];
assert.ok(JSON.stringify(kept).length <= CAP, JSON.stringify(kept).length);
assert.strictEqual(kept.ex[kept.ex.length - 1].q, "q5");
assert.ok(kept.ex.length < 6);
const huge = conv("huge", "one question", 2000);  // one answer larger than the cap: its end is cut and says so
store.put(huge);
const cut = store.read()[0].ex[0].items[0];
assert.ok(JSON.stringify(store.read()[0]).length <= CAP);
assert.strictEqual(cut.cut, true);
""")
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_a_full_browser_drops_the_oldest_conversation_and_never_throws(self) -> None:
        done = run_node(PRE + r"""
const first = JSON.stringify({v: 1, convs: [conv("x", "q")]}).length;
const storage = new Storage(first * 2.5), store = makeStore(storage);
for (let n = 1; n <= 5; n++) store.put(conv("c" + n, "question " + n));
const ids = store.read().map((c) => c.id);
assert.strictEqual(ids[0], "c5");
assert.ok(ids.length >= 1 && ids.length <= 3, ids.join());
const none = makeStore(new Storage(10));
none.put(conv("z", "q"));  // no room even for one: nothing kept, no error
assert.deepStrictEqual(none.read(), []);
""")
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_broken_storage_reads_as_empty_and_an_empty_conversation_is_not_kept(self) -> None:
        done = run_node(PRE + r"""
const storage = new Storage();
storage.setItem(KEY, "{not json");
assert.deepStrictEqual(makeStore(storage).read(), []);
storage.setItem(KEY, JSON.stringify({v: 2, convs: [conv("a", "q")]}));
assert.deepStrictEqual(makeStore(storage).read(), []);
storage.setItem(KEY, JSON.stringify({v: 1, convs: [{id: 1}, null, conv("ok", "q")]}));
assert.deepStrictEqual(makeStore(storage).read().map((c) => c.id), ["ok"]);
const store = makeStore(new Storage());
store.put({id: "e", at: 0, title: "", chat: null, ex: []});
assert.deepStrictEqual(store.read(), []);
""")
        self.assertEqual(done.returncode, 0, done.stderr)


class WiringTests(unittest.TestCase):
    def test_nothing_runs_at_rest_in_the_help_file(self) -> None:
        top = HELP.replace(STORE, "")
        for banned in ("setInterval(", "pollEvery("):
            self.assertNotIn(banned, HELP)
        self.assertEqual(len(re.findall(r"inFront\(look", HELP)), 2)  # the only waits: the next look of a running answer
        self.assertNotIn("fetch(", HELP)
        self.assertEqual(HELP.count("SERVE.post("), 1)  # one door, called only by ask, view, stop, reset
        self.assertIn("if (watching) return;", top)
        self.assertIn("if (ex.running) inFront(look, POLL);", HELP)  # the loop ends with the turn
        self.assertNotIn("load();\n  function", between(HELP, "function attach", "return {attach"))  # attach reads no storage: only the first open does

    def test_the_question_mark_opens_the_window_and_the_knowledge_base_extra_asks_in_it(self) -> None:
        dock = (WEB / "dock.js").read_text(encoding="utf-8")
        self.assertIn("HELP.attach(button)", dock)
        self.assertNotIn('start("harness-help", box.value', dock)
        self.assertIn('HELP.ask(words || item.words)', dock)
        self.assertNotIn('<section class="dock-panel"', dock)

    def test_the_file_and_its_style_are_on_every_page_that_has_the_dock(self) -> None:
        source = (ENGINE / "modules" / "task" / "taskhtml.py").read_text(encoding="utf-8")
        self.assertEqual(len(re.findall(r'"help\.js", "dock\.js"', source)), 4)
        self.assertIn('*(["help.css"] if "help.js" in scripts else [])', source)
        self.assertTrue((WEB / "help.css").is_file())

    def test_every_word_the_window_uses_is_in_both_languages_and_on_the_page(self) -> None:
        en = json.loads((ENGINE / "core" / "messages.en.json").read_text(encoding="utf-8"))
        zh = json.loads((ENGINE / "core" / "messages.zh.json").read_text(encoding="utf-8"))
        used = {key for key in re.findall(r'"(dock\.help\.[a-z.0-9]+)"', HELP) if not key.endswith(".")} | {f"dock.help.step.{name}" for name in ("opening", "waking", "reading", "writing")} | {f"dock.help.stage.{name}" for name in ("reading", "writing")}
        for key in used:
            self.assertIn(key, en, key)
            self.assertIn(key, zh, key)
            self.assertTrue(key.startswith(taskhtml.TEXT_PREFIXES), key)

    def test_enter_never_stops_an_answer_and_the_running_step_counts_up(self) -> None:
        """1.9.8 (real test, 2026-12-05): Enter in the box while the page thought an answer ran pressed Stop and the follow-up was lost; the step that ran showed no time (a 6 min wait looked like 1 s)."""
        source = (WEB / "help.js").read_text(encoding="utf-8")
        self.assertIn("if (isEnter(event) && !event.shiftKey) { event.preventDefault(); if (!running()) go(); }", source)
        self.assertIn("i === at && ex.running ? secs(marks[i], Date.now())", source)

    def test_the_window_is_resizable_from_every_edge_and_corner(self) -> None:
        self.assertEqual(re.findall(r'"([nsew]{1,2})"', between(HELP, "const grips", "));") ), ["n", "s", "e", "w", "ne", "nw", "se", "sw"])


if __name__ == "__main__":
    unittest.main()
