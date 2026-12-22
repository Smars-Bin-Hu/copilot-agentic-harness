"""An agent's words are drawn as Markdown everywhere (common.js MDLITE), a hover and a one-line row show them without the marks, and nothing in them becomes HTML or an unsafe link. Run in node with a small `h`."""

from __future__ import annotations

import json
import shutil
import subprocess
import unittest
from pathlib import Path
from typing import Any, List

import support  # noqa: F401 - puts the engine on the path

from modules.task import chatask, chatlive, mdtree

WEB = Path(__file__).resolve().parents[1] / "engine" / "modules" / "task" / "web"
NODE = shutil.which("node")

HEAD = r"""
const esc = (v) => String(v).replace(/&/g, "&amp;").replace(/</g, "&lt;");
class El { constructor(tag, attrs, kids) { this.tag = tag; this.attrs = attrs || {}; this.kids = kids.flat(9).filter((k) => k !== null && k !== undefined && k !== false); this.classList = {on: new Set(), toggle: (n, v) => { if (v) this.classList.on.add(n); else this.classList.on.delete(n); }}; }
  get childNodes() { return this.kids; } addEventListener() {} replaceChildren(...n) { this.kids = n.flat(9); }
  get html() { return "<" + this.tag + (this.attrs.href ? " href=" + this.attrs.href : "") + ">" + show(this.kids) + "</" + this.tag + ">"; } }
const show = (list) => list.map((one) => (one instanceof El ? one.html : esc(one))).join("");
const h = (tag, attrs, ...kids) => new El(tag, attrs, kids);
const t = (key) => key, copyCommand = () => {};
"""


def run(body: str) -> Any:
    text = (WEB / "common.js").read_text(encoding="utf-8")
    start = text.index("const MDLITE = ")
    script = HEAD + text[start:text.index("\n})();", start) + 6] + "\nconsole.log(JSON.stringify((() => {" + body + "})()));"
    return json.loads(subprocess.run([NODE or "node", "-e", script], capture_output=True, text=True, encoding="utf-8", check=True).stdout)


def lines(name: str, texts: List[str]) -> List[str]:
    drawn = "show(MDLITE.line(text))" if name == "line" else f"MDLITE.{name}(text)"
    return run(f"return {json.dumps(texts)}.map((text) => {drawn});")


@unittest.skipUnless(NODE, "node is needed")
class LineTests(unittest.TestCase):
    def test_the_marks_become_nodes(self) -> None:
        self.assertEqual(lines("line", ["## **Which** `env`?", "*a* _b_ ~~c~~", "[doc](https://x.example/a)", "**use `x`**", "\u4e2d\u6587*\u5f3a\u8c03*\u4e2d\u6587"]),
                         ["<b>Which</b> <code>env</code>?", "<em>a</em> <em>b</em> <s>c</s>", "<a href=https://x.example/a>doc</a>", "<b>use <code>x</code></b>", "\u4e2d\u6587<em>\u5f3a\u8c03</em>\u4e2d\u6587"])

    def test_names_paths_and_expressions_stay(self) -> None:
        same = ["COUNT(*) and SUM(*)", "SELECT * FROM a WHERE b * c", "snake_case_name and __init__.py", "src/_a_/b and src/*/x/*", "*.py and *.js", "half **open and `tick", "a_b_ _c"]
        self.assertEqual(lines("line", same), same)
        self.assertEqual(lines("plain", same), same)

    def test_no_html_and_no_unsafe_link(self) -> None:
        self.assertEqual(lines("line", ["<img src=x onerror=alert(1)> **b**", "[go](javascript:alert)", "[go](data:text/html,x)", "[f](DEV/a.sql)"]),
                         ["&lt;img src=x onerror=alert(1)> <b>b</b>", "go (javascript:alert)", "go (data:text/html,x)", "f (DEV/a.sql)"])

    def test_plain_keeps_words_lines_and_code(self) -> None:
        text = "# Title\n- **a** `b*c*`\n\n```sql\nselect **x**\n```\n| a | b |\n|---|---|\n| `1` | 2 |"
        self.assertEqual(lines("plain", [text]), ["Title\n- a b*c*\n\nselect **x**\n| a | b |\n| 1 | 2 |"])
        self.assertEqual(lines("flat", [text, "```\nonly code\n```", ""]), ["Title a b*c* | a | b | | 1 | 2 |", "only code", ""])
        self.assertEqual(lines("plain", ["Which? | Env | Rows | |---|---:| | DEV | 1 |"]), ["Which? | Env | Rows | | | DEV | 1 |"])

    def test_a_long_text_of_open_marks_is_quick(self) -> None:
        took = run("""const t0 = Date.now(); for (const one of ["*a ", "_a ", "**a ", "~~a\\n", "[a", "`a\\n", "```a\\n"]) { MDLITE.line(one.repeat(20001)); MDLITE.plain(one.repeat(20001)); } return Date.now() - t0;""")
        self.assertLess(took, 5000)

    def test_fill_draws_the_tree_and_falls_back_to_the_line(self) -> None:
        tree = mdtree.blocks_of("Pick:\n\n- **a**\n- `b`\n\n| x | y |\n|---|---|\n| 1 | <b>2</b> |\n\n[bad](javascript:x)")
        html, on, line = run("const box = h('div'), has = () => box.classList.on.has('sa-md'); MDLITE.fill(box, 'raw', " + json.dumps(tree) + "); const one = [show(box.kids), has()]; MDLITE.fill(box, '**raw**', null); return [...one, show(box.kids) + has()];")
        self.assertIn("<ul><li><strong>a</strong></li><li><code>b</code></li></ul>", html)
        self.assertIn("&lt;b>2&lt;/b>", html)
        self.assertNotIn("href=", html)
        self.assertTrue(on)
        self.assertEqual(line, "<b>raw</b>false")


class TreeTests(unittest.TestCase):
    def test_a_question_carries_the_tree_of_its_words(self) -> None:
        asked = {"id": "i", "chat": "c", "kind": "chatInput", "request": {"id": "r", "message": "**Pick** one:\n\n- a\n- b", "questions": [{"id": "q", "kind": "text", "title": "T", "message": "`x`?"}]}}
        asked["kind"] = chatask.CHAT_INPUT
        view = chatask.shown(asked)
        assert view is not None
        self.assertEqual([one["t"] for one in view["text_blocks"]], ["p", "ul"])
        self.assertEqual(view["questions"][0]["message_blocks"], mdtree.blocks_of("`x`?", True))
        self.assertEqual(view["text"], "**Pick** one:\n\n- a\n- b")  # the words themselves are not changed

    def test_line_ends_are_kept_in_a_question_and_not_in_code_or_a_table(self) -> None:
        kinds = lambda text: [[one["t"] for one in block.get("spans", [])] or block["t"] for block in mdtree.blocks_of(text, True)]  # noqa: E731
        self.assertEqual(kinds("one\ntwo\n\n# H\nthree"), [["text", "br", "text"], ["text"], ["text"]])
        self.assertEqual(mdtree.blocks_of("```\na\nb\n```\n\n| a |\n|---|\n| 1 |", True), mdtree.blocks_of("```\na\nb\n```\n\n| a |\n|---|\n| 1 |"))
        self.assertEqual([one["t"] for one in mdtree.blocks_of("- a\n  more\n- b", True)[0]["items"][0]["spans"]], ["text", "br", "text"])

    def test_the_super_agents_message_is_laid_out_and_a_typed_one_is_not(self) -> None:
        said = {"source": "super", "text": "**a**\n\n- b"}
        chatlive.lay_out(said)
        self.assertEqual([one["t"] for one in said["blocks"]], ["p", "ul"])
        said = {"source": "person", "text": "**a**"}
        chatlive.lay_out(said)
        self.assertNotIn("blocks", said)

    def test_only_an_agents_prompt_is_laid_out(self) -> None:
        typed = chatlive.said_item({"id": "t", "message": {"origin": {"kind": "user"}, "text": "**mine**"}})
        assert typed is not None
        self.assertNotIn("blocks", typed)


if __name__ == "__main__":
    unittest.main()
