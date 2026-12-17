"""The task page (M16): markdown read into a tree that the page draws without markup, and /task/<name> on the board server."""

from __future__ import annotations

import io
import json
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock
from pathlib import Path

import support  # noqa: F401  (puts the engine on sys.path)
from support import confirm_requirement
from test_boardserve import ServeCase

from taskcase import TASK

from core import approval, messages, tasks
from modules.task.common import CommandError
from modules.task import mdtree, task as task_ops, taskboard, taskdesk


ENGINE_WEB = Path(__file__).resolve().parents[1] / "engine" / "modules" / "task" / "web"


class CsvTableTests(unittest.TestCase):
    """The Intake tab shows a CSV file as a table: its reader and writer (in `desk.js`) must give the file back as the converter wrote it."""

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_the_csv_reader_and_writer_keep_quotes_commas_and_line_breaks_in_a_cell(self) -> None:
        source = (ENGINE_WEB / "desk.js").read_text(encoding="utf-8")
        helpers = source[source.index("function parseCsv"): source.index("// The table view of a CSV")]
        script = helpers + r"""
const assert = require("assert");
const sample = 'a,"b ""q"" x",c\n"line1\n- Fields containing ""X"" must",2,"x,y"\n\n3,,\n';
const rows = parseCsv(sample);
assert.deepStrictEqual(rows, [["a", 'b "q" x', "c"], ['line1\n- Fields containing "X" must', "2", "x,y"], ["3", "", ""]]);
assert.strictEqual(toCsv(rows), 'a,"b ""q"" x",c\n"line1\n- Fields containing ""X"" must",2,"x,y"\n3,,\n');
assert.deepStrictEqual(parseCsv("a,b\r\nc,d"), [["a", "b"], ["c", "d"]]);
assert.deepStrictEqual(parseCsv(""), []);
assert.deepStrictEqual(parseCsv('a\tb,c\n"x\ty"\t2\n', "\t"), [["a", "b,c"], ["x\ty", "2"]]);
"""
        self.run_js(script)

    def run_js(self, script: str) -> None:
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "csv_check.js"
            file.write_text(script, encoding="utf-8")
            done = subprocess.run(["node", str(file)], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)

    FAKE_PAGE = r"""
const assert = require("assert");
const node = (tag, attrs, kids) => ({tag, attrs: attrs || {}, kids, hidden: false, disabled: false, textContent: "", addEventListener() {}, replaceChildren(...items) { this.kids = items; }});
const h = (tag, attrs, ...kids) => node(tag, attrs, kids.flat(Infinity).filter((kid) => kid !== null && kid !== undefined));
const t = (key, args) => key + (args ? " " + JSON.stringify(args) : "");
const all = (item, tag) => (!item || typeof item !== "object" ? [] : [...(item.tag === tag ? [item] : []), ...(item.kids || []).flatMap((kid) => all(kid, tag))]);
"""

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_the_table_of_the_files_tab_only_reads_and_every_row_has_every_column(self) -> None:
        source = (ENGINE_WEB / "desk.js").read_text(encoding="utf-8")
        script = self.FAKE_PAGE + source[source.index("function parseCsv"): source.index("function intakeEditor")] + r"""
const edit = {text: "a,b,c\n1\n2,3,4,5\n", delimiter: ","};
csvLoad(edit, true);
assert.strictEqual(edit.view, "table");
const shown = csvTable(edit, "REF/x.csv");
assert.strictEqual(all(shown, "tr").length, 3, "the head and two rows");
assert.deepStrictEqual(all(shown, "tr").slice(1).map((row) => all(row, "td").length), [5, 5], "the number and the widest row's four columns");
assert.strictEqual(all(shown, "input").filter((item) => item.attrs.type === "checkbox").length, 0);
assert.strictEqual(all(shown, "button").filter((item) => !item.hidden).length, 0, "nothing is picked or deleted, and every row is drawn");
assert.strictEqual(all(shown, "p").length, 0, "the note on picking is Intake's");
const intake = csvTable(edit);
assert.strictEqual(all(intake, "input").filter((item) => item.attrs.type === "checkbox").length, 2, "Intake still picks");
const long = {text: "a,b\n" + "x,y\n".repeat(200000)};
csvLoad(long, true);
const big = csvTable(long, "REF/long.csv");
assert.strictEqual(all(big, "tr").length, 201, "200 rows are drawn at first");
const short = {text: "a\n".repeat(200000)};
csvLoad(short, true);
assert.strictEqual(short.view, "text", "one column may not be a comma file");
csvTable(short, "REF/one.csv");  // a file of short lines: it used to be too many arguments for Math.max
"""
        self.run_js(script)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_text_cut_short_loses_the_row_it_ended_in(self) -> None:
        source = (ENGINE_WEB / "desk.js").read_text(encoding="utf-8")
        script = self.FAKE_PAGE + source[source.index("function parseCsv"): source.index("function intakeEditor")] + source[source.index("const fileTables = {};"): source.index("function textFile")] + r"""
assert.deepStrictEqual(fileTable("cut", 'a,b\n1,2\n3,"par', true, ",").rows, [["a", "b"], ["1", "2"]]);
assert.deepStrictEqual(fileTable("whole", "a,b\n1,2\n", false, ",").rows, [["a", "b"], ["1", "2"]]);
assert.strictEqual(fileTable("whole", "another text", false, ",").rows.length, 2, "what the person did with a table stays while the page is open");
"""
        self.run_js(script)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_a_file_is_asked_for_once_while_it_loads_and_after_it_failed(self) -> None:
        """A workbook takes seconds, and a redraw in between asked again; a file that failed was asked for again by the redraw of its own failure, for ever."""
        source = (ENGINE_WEB / "desk.js").read_text(encoding="utf-8")
        script = r"""
const assert = require("assert");
const fileCache = {}, desk = {name: "job"}, FILE_KINDS = ["markdown", "text", "sheet"];
const served = () => true;
let posts = 0, draws = 0, answer = null;
const draw = () => { draws++; };
const SERVE = {post: () => { posts++; return new Promise((resolve, reject) => { answer = {resolve, reject}; }); }};
""" + source[source.index("function fileLoad"): source.index("function filesTab")] + r"""
const item = {path: "REF/book.xlsx", kind: "sheet"};
fileLoad(item);
fileLoad(item);
assert.strictEqual(posts, 1, "a redraw while it loads does not ask again");
answer.reject(new Error("gone"));
setImmediate(() => {
  assert.strictEqual(fileCache[item.path], null);
  assert.strictEqual(draws, 1);
  fileLoad(item);
  assert.strictEqual(posts, 1, "a failed file is not asked for in a loop");
});
"""
        self.run_js(script)

    def test_every_text_of_the_table_view_is_written_in_both_languages(self) -> None:
        source = (ENGINE_WEB / "desk.js").read_text(encoding="utf-8")
        import re

        keys = set(re.findall(r'"(desk\.intake\.(?:csv|view)\.[a-z.]+)"', source))
        self.assertGreaterEqual(len(keys), 9, keys)
        for language in ("en", "zh"):
            table = json.loads((Path(__file__).resolve().parents[1] / "engine" / "core" / f"messages.{language}.json").read_text(encoding="utf-8"))
            self.assertEqual(sorted(key for key in keys if key not in table), [], language)


def kinds(spans):
    return [span["t"] for span in spans]


class CodeCompareTests(ServeCase):
    """The code compare of the Changes tab (`diffview.js`): the unified diff and the new code give back both files; the new code is sent with the page."""

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_the_rows_give_back_the_old_and_the_new_file(self) -> None:
        script = r"""
const assert = require("assert");
const DiffView = require(process.argv[2]);
const old = ["a", "b", "c", "d", "e", "f", "g", "h", "i", "j", "k", "l"];
const fresh = ["a", "b", "C", "c2", "d", "e", "f", "g", "h", "i", "j", "k"];
const diff = ["diff --git a/x.sql b/x.sql", "--- a/x.sql", "+++ b/x.sql", "@@ -1,6 +1,7 @@", " a", " b", "-c", "+C", "+c2", " d", " e", " f", "@@ -10,3 +11,2 @@", " j", " k", "-l"];
const [file] = DiffView.parse(diff);
assert.strictEqual(file.status, "modify");
const rows = DiffView.rows(file, fresh);
const before = rows.filter((row) => row.t !== "sep" && row.t !== "add").map((row) => row.a);
const after = rows.filter((row) => row.t !== "sep" && row.t !== "del").map((row) => row.b);
assert.deepStrictEqual(before, old);
assert.deepStrictEqual(after, fresh);
assert.deepStrictEqual(rows.filter((row) => row.t === "chg").map((row) => [row.a, row.b]), [["c", "C"]]);  // a removed line next to an added one sits side by side
assert.strictEqual(rows.find((row) => row.t === "add").b, "c2");
const long = [...Array(10).fill({t: "ctx"}), {t: "chg"}, ...Array(10).fill({t: "ctx"})];
assert.deepStrictEqual(DiffView.fold(long, new Set()).filter((row) => row.t === "fold").map((row) => [row.id, row.count]), [[0, 7], [11, 7]]);  // three lines stay next to the change
assert.strictEqual(DiffView.fold(long, new Set([0])).length, long.length - 7 + 1 + 0, "an opened run is shown whole");
assert.strictEqual(DiffView.fold(rows, new Set()).length, rows.length, "a short unchanged run is not folded");
// without the new code only the changed places are there, with a mark where lines are left out
const part = DiffView.rows(file, null);
assert.deepStrictEqual(part.filter((row) => row.t === "sep").length, 2);
// a created file and a deleted file have no @@ line; a line of the new file that starts with "+++" or "-- " is code
const more = DiffView.parse(["# header", "diff --git a/n.sql b/n.sql", "--- /dev/null", "+++ b/n.sql", "+select 1", "+-- note", "+++ x", "diff --git a/d.sql b/d.sql", "deleted file", "--- a/d.sql", "+++ /dev/null", "-gone", "diff --git a/p.bin b/p.bin", "binary"]);
assert.deepStrictEqual(more.map((item) => [item.path, item.status]), [["n.sql", "create"], ["d.sql", "delete"], ["p.bin", "modify"]]);
assert.deepStrictEqual(DiffView.rows(more[0], null).map((row) => [row.t, row.n, row.b]), [["add", 1, "select 1"], ["add", 2, "-- note"], ["add", 3, "++ x"]]);
assert.deepStrictEqual(DiffView.rows(more[1], null).map((row) => [row.t, row.o, row.a]), [["del", 1, "gone"]]);
assert.strictEqual(more[2].note, "binary");
// a removed line that starts with "--" (an SQL comment) is a line of the hunk, not a file header
const comment = DiffView.parse(["diff --git a/q.sql b/q.sql", "--- a/q.sql", "+++ b/q.sql", "@@ -1,2 +1,1 @@", "--- old comment", " keep"]);
assert.strictEqual(comment.length, 1);
assert.deepStrictEqual(comment[0].hunks[0].lines[0], {k: "-", v: "-- old comment"});
// the write-back plan has no list of files: the +/- counts are read from its hunks
assert.deepStrictEqual(more.map(DiffView.counts).slice(0, 2), [{path: "n.sql", action: "create", added: 3, removed: 0}, {path: "d.sql", action: "delete", added: 0, removed: 1}]);
assert.deepStrictEqual(DiffView.counts(file), {path: "x.sql", action: "modify", added: 2, removed: 2});
// the part of a line that changed
assert.deepStrictEqual(DiffView.inline("select a from t", "select b from t"), {head: 7, tail: 7});
"""
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "compare_check.js"
            file.write_text(script, encoding="utf-8")
            done = subprocess.run(["node", str(file), str(ENGINE_WEB / "diffview.js")], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_the_page_sends_the_new_code_of_a_changed_file(self) -> None:
        task = taskdesk.row_of(self.root, "job1")["task"]
        dev = tasks.dev_dir(self.root, task)
        (dev / "repo").mkdir(parents=True, exist_ok=True)
        (dev / "repo" / "a.sql").write_text("select 1\nfrom t\n", encoding="utf-8")
        (dev / "repo" / "b.sql").write_text("new\n", encoding="utf-8")
        (dev / "repo" / "big.sql").write_text("x\n" * (taskdesk.MAX_CODE_LINES + 1), encoding="utf-8")
        (dev / "repo" / "c.bin").write_bytes(b"\xff\xfe\x00")
        items = [{"path": f"repo/{name}", "action": action, "added": 1, "removed": 0} for name, action in (("a.sql", "modify"), ("b.sql", "create"), ("big.sql", "modify"), ("c.bin", "modify"), ("gone.sql", "modify"))]
        with mock.patch.object(taskdesk.task_ops, "changes", return_value=(items, "# header\n")):
            found = {item["path"]: item for item in taskdesk.changed(self.root, task, tasks.read(self.root, task))["files"]}
        self.assertEqual(found["repo/a.sql"]["text"], ["select 1", "from t"])
        for name in ("b.sql", "big.sql", "c.bin", "gone.sql"):  # a created file is in the diff whole; the others cannot or need not be sent
            self.assertNotIn("text", found[f"repo/{name}"], name)

    def test_the_page_lists_the_fetched_files_left_as_they_were(self) -> None:
        task = taskdesk.row_of(self.root, "job1")["task"]
        items = [{"path": "repo/a.sql", "action": "modify", "added": 1, "removed": 1}, {"path": "repo/b.sql", "action": "unchanged", "added": 0, "removed": 0}]
        with mock.patch.object(taskdesk.task_ops, "changes", return_value=(items, "# header\n")):
            found = taskdesk.changed(self.root, task, tasks.read(self.root, task))
        self.assertEqual([item["path"] for item in found["files"]], ["repo/a.sql"])
        self.assertEqual(found["unchanged_files"], ["repo/b.sql"])
        self.assertEqual(found["unchanged"], 1)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_a_changed_part_of_a_line_is_marked(self) -> None:
        script = r"""
const assert = require("assert");
const DiffView = require(process.argv[2]);
assert.deepStrictEqual(DiffView.pieces("select a, b from t", "select a, c from t"), [["select a, ", false], ["b", true], [" from t", false]]);
assert.deepStrictEqual(DiffView.pieces("col_030_renamed", "col_030"), [["col_030", false], ["_renamed", true]]);
assert.deepStrictEqual(DiffView.pieces("abc", "xyz"), [["abc", false]]);  // all of it differs: no mark
assert.deepStrictEqual(DiffView.pieces("x".repeat(700), "y"), [["x".repeat(700), false]]);  // a very long line is not compared
"""
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "pieces_check.js"
            file.write_text(script, encoding="utf-8")
            done = subprocess.run(["node", str(file), str(ENGINE_WEB / "diffview.js")], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_every_text_of_the_compare_is_written_in_both_languages(self) -> None:
        import re

        keys = set(re.findall(r'"(desk\.diff\.[a-z.]+)"', (ENGINE_WEB / "diffview.js").read_text(encoding="utf-8")))
        keys |= {"desk.diff." + name for name in ("split", "unified", "raw")}  # the modes are named by their keys
        for language in ("en", "zh"):
            table = json.loads((Path(__file__).resolve().parents[1] / "engine" / "core" / f"messages.{language}.json").read_text(encoding="utf-8"))
            self.assertEqual(sorted(key for key in keys if key not in table), [], language)

    def test_the_page_carries_the_compare_in_its_own_files(self) -> None:
        from modules.task import taskhtml

        page = taskhtml.desk_page(taskdesk.desk(self.root, "job1"))
        self.assertIn("const DiffView", page)
        self.assertIn(".dv-pane", page)


class HighlightTests(ServeCase):
    """The colours of code in the Files tab and in fenced blocks (`highlight.js`)."""

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_the_scanner_colours_what_it_should_and_loses_no_text(self) -> None:
        script = r"""
const assert = require("assert");
const Highlight = require(process.argv[2]);
const classes = (lang, text) => Object.fromEntries(Highlight.tokens(text, lang).filter((token) => token[0]).map((token) => [token[1], token[0]]));
const samples = {
  sql: "-- c\nSELECT COUNT(*) FROM [dbo].[T] WHERE a = 'x''y' AND b = @p /* m */;",
  bash: "# c\nfor f in *.sql; do echo \"$f\" | tee --append $LOG; done",
  powershell: "function Get-A { Write-Host \"x $y\" -Force }",
  python: "def f(x):\n    '''doc\n    more'''\n    return None  # c",
  csharp: "public class A { string s = @\"a\"\"b\"; }",
  json: '{"a": [1, true, null, {"b": "c"}]}',
  yaml: "a: 1\nb: don't\n",
  xml: '<a id="1">don\'t &amp; x</a>',
  ini: "[s]\nk = v ; x\n",
  csv: 'a,"b,\nc",d\n1,2,3\r\n',
  diff: "--- a\n+++ b\n@@ -1 +1 @@\n-x\n+y\n",
  js: "const a = `t` + 'u'; // c",
};
for (const [lang, text] of Object.entries(samples)) assert.strictEqual(Highlight.tokens(text, lang).map((token) => token[1]).join(""), text, lang);  // the texts, put together, are the text
assert.deepStrictEqual(classes("sql", samples.sql), {"-- c": "com", SELECT: "kw", COUNT: "fn", FROM: "kw", "[dbo]": "id", "[T]": "id", WHERE: "kw", "'x''y'": "str", AND: "kw", "@p": "var", "/* m */": "com"});
assert.strictEqual(classes("bash", samples.bash)["$LOG"], "var");
assert.strictEqual(classes("bash", "echo $# # real comment")["# real comment"], "com");  // `$#` is not a comment
assert.strictEqual(classes("bash", "a=1 # x")["# x"], "com");
assert.strictEqual(classes("powershell", samples.powershell)["Get-A"], "fn");
assert.strictEqual(classes("python", samples.python)["'''doc\n    more'''"], "str");
assert.strictEqual(classes("python", samples.python)["None"], "num");
assert.strictEqual(classes("csharp", samples.csharp)['@"a""b"'], "str");  // a doubled quote stays inside a verbatim string
assert.deepStrictEqual(classes("json", samples.json), {'"a"': "key", "1": "num", true: "kw", null: "kw", '"b"': "key", '"c"': "str"});
assert.strictEqual(classes("yaml", samples.yaml)["a"], "key");
assert.ok(!Object.values(classes("yaml", samples.yaml)).includes("str"), "an apostrophe in a word does not open a string");
assert.strictEqual(classes("xml", samples.xml)['"1"'], "str");
assert.strictEqual(Object.values(classes("xml", samples.xml)).filter((kind) => kind === "str").length, 1);  // the apostrophe of a word in the text is not a string
assert.strictEqual(classes("ini", samples.ini)["[s]"], "type");
// a CSV cell with a quote holds the delimiter and the line break; the column colours go on after it
const cells = Highlight.tokens(samples.csv, "csv").filter((token) => token[0] && token[0] !== "sep").map((token) => token[0]);
assert.deepStrictEqual(cells, ["c0 hd", "c1 hd", "c2 hd", "c0", "c1", "c2"]);
assert.deepStrictEqual(Object.values(classes("diff", samples.diff)).slice(-2), ["del", "add"]);
// the name of a file or a fence says the language
assert.deepStrictEqual(["a/b/LOAD.SQL", "sql title=x", "run.sh", "x.ps1", "m.py", "J.cs", "c#", "d.csv", "notes.txt", "README.md", "Makefile", ""].map(Highlight.language),
  ["sql", "sql", "bash", "powershell", "python", "csharp", "csharp", "csv", "", "", "", ""]);
// no language, or a text that is too long: plain, one piece
assert.deepStrictEqual(Highlight.tokens("select 1", ""), [["", "select 1"]]);
assert.strictEqual(Highlight.tokens("x".repeat(400000), "sql").length, 1);
// an unclosed string ends at the end of the line and does not stop the scan
assert.strictEqual(Highlight.tokens("select 'open\nselect 2", "sql").map((token) => token[1]).join(""), "select 'open\nselect 2");
assert.strictEqual(Highlight.label("csharp"), "C#");
// a path is read by the type at its end: a folder or a name with spaces does not hide it (B-sql-space)
assert.deepStrictEqual(["DEV/repo/ETL/Stored Procedures/ETL.ap_load.sql", "REF/My Job.SQL", "DEV/p/Load Orders.dtsx", "DEV/db/GCdata.sqlproj", "REF/a b/notes.txt", "REF/Makefile"].map(Highlight.fileLanguage),
  ["sql", "sql", "xml", "xml", "", ""]);
"""
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "highlight_check.js"
            file.write_text(script, encoding="utf-8")
            done = subprocess.run(["node", str(file), str(ENGINE_WEB / "highlight.js")], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_the_files_tab_opens_the_code_files_of_a_pipeline_team_as_text(self) -> None:
        from modules.task import taskfiles

        for name in ("Job.cs", "run.sh", "deploy.ps1", "load.sql", "job.py", "cfg.yml", "x.csv", "build.bash", "Load Orders.dtsx", "GCdata.sqlproj", "Sales.rdl", "app.config", "All.sln"):
            self.assertEqual(taskfiles.kind_of(Path(name)), "text", name)

    def test_the_page_carries_the_colours_in_its_own_files(self) -> None:
        from modules.task import taskhtml

        page = taskhtml.desk_page(taskdesk.desk(self.root, "job1"))
        self.assertIn("const Highlight", page)
        self.assertIn(".tok-kw", page)
        self.assertLess(page.index("const Highlight"), page.index("const DiffView"))  # the compare may use it, so it comes first


class ChecklistLayoutTests(unittest.TestCase):
    """A step of a checklist with a long text (B-todo-wrap): the text sits beside its box and wraps there; it must not drop below the box."""

    def test_the_text_of_a_step_takes_the_rest_of_the_line_beside_the_box(self) -> None:
        css = (ENGINE_WEB / "page.css").read_text(encoding="utf-8")
        self.assertIn("ul.checks li>.txt{flex:1 1 0;min-width:0", css)  # in a wrapping flex line, a text as wide as its own length goes to the next line
        self.assertIn("ul.checks li>:not(.box):not(.txt){flex:1 1 100%", css)  # what is under the step (a nested list, a paragraph) has a line of its own
        self.assertIn('h("span", {class: "txt"}, inline(item.spans), item.now ?', (ENGINE_WEB / "desk.js").read_text(encoding="utf-8"))  # the step's text, and the Now mark of the step in progress (G8)


class PageScrollTests(unittest.TestCase):
    """A click in a list that scrolls by itself (the Files tab, the files of a compare) must not send the list back to its top (B-files-scroll)."""

    def test_a_redraw_puts_a_list_back_where_it_was(self) -> None:
        desk = (ENGINE_WEB / "desk.js").read_text(encoding="utf-8")
        self.assertIn('querySelectorAll("[data-keep]")', desk)
        self.assertIn('"data-keep": "files-list"', desk)
        self.assertIn('"data-keep": "dv-files." + key', (ENGINE_WEB / "diffview.js").read_text(encoding="utf-8"))

    def test_a_file_the_page_never_asks_for_is_not_loading_for_good(self) -> None:
        desk = (ENGINE_WEB / "desk.js").read_text(encoding="utf-8")
        start = desk.index("function fileView(item)")
        body = desk[start:desk.index("function fileLoad(item)")]
        self.assertLess(body.index('t("desk.files.other"'), body.index('t("desk.files.loading")'))  # an "other" file says so before "Loading…"
        self.assertIn('t("desk.files.saved")', body)


class ImageTests(unittest.TestCase):
    def test_an_image_is_a_path_inside_the_task_and_a_picture_type(self) -> None:
        tree = mdtree.parse("![shot](evidence/DEV/run1-1.png) ![up](../../x.png) ![web](https://a/b.png) ![svg](a.svg) ![win](C:\\a.png) ![abs](/etc/a.png)\n")
        spans = mdtree.resolve_images(tree["blocks"], "TEST")[0]["spans"]
        self.assertEqual(spans[0], {"t": "img", "alt": "shot", "src": "TEST/evidence/DEV/run1-1.png"})
        self.assertEqual([span["t"] for span in spans if span["t"] != "text" or span["v"] != " "], ["img", "text", "text", "text", "text", "text"], "the others are their words")


class MarkdownTests(unittest.TestCase):
    def test_what_task_files_use(self) -> None:
        tree = mdtree.parse("# Plan\n\nSee **this** and `code` and *that*.\n\n| a | b |\n| --- | ---: |\n| 1 | x \\| y |\n\n```sql\nselect 1;\n```\n\n> note\n\n---\n")
        self.assertEqual([block["t"] for block in tree["blocks"]], ["h", "p", "table", "code", "quote", "hr"])
        self.assertEqual(kinds(tree["blocks"][1]["spans"]), ["text", "b", "text", "code", "text", "i", "text"])
        self.assertEqual(tree["blocks"][2]["align"], ["", "right"])
        self.assertEqual(tree["blocks"][2]["rows"][0][1], [{"t": "text", "v": "x | y"}])
        self.assertEqual(tree["blocks"][3], {"t": "code", "lang": "sql", "text": "select 1;"})

    def test_a_star_that_closes_a_bracket_is_text(self) -> None:
        """B62: a reviewer wrote `COUNT(*)` twice on one line and the page made the words between them italic."""
        line = "COUNT(*) of dw equal to COUNT(*) of stg, and *this* stays italic"
        self.assertEqual(kinds(mdtree.spans(line)), ["text", "i", "text"])
        self.assertEqual(mdtree.spans(line)[0]["v"], "COUNT(*) of dw equal to COUNT(*) of stg, and ")

    def test_a_file_from_windows_keeps_its_first_heading(self) -> None:
        """Windows PowerShell and Notepad write a BOM and CRLF; the BOM used to turn `# TODO` into a paragraph."""
        for text in ("# TODO\n\n- [ ] a\n", "\ufeff# TODO\n\n- [ ] a\n", "# TODO\r\n\r\n- [ ] a\r\n", "\ufeff# TODO\r\n\r\n- [ ] a\r\n"):
            self.assertEqual([block["t"] for block in mdtree.parse(text)["blocks"]], ["h", "ul"], repr(text))

    def test_nested_checklists_and_their_progress(self) -> None:
        tree = mdtree.parse("- [x] one\n- [ ] two\n  - [x] two a\n  - [ ] two b\n- plain\n\n3. three\n4. four\n")
        items = tree["blocks"][0]["items"]
        self.assertEqual([item["check"] for item in items], [True, False, None])
        self.assertEqual([item["check"] for item in items[1]["blocks"][0]["items"]], [True, False])
        self.assertEqual(tree["blocks"][1]["start"], 3)

    def test_nothing_an_agent_writes_becomes_markup_or_a_dangerous_link(self) -> None:
        tree = mdtree.parse('<script>alert(1)</script>\n\n[a](javascript:alert(1)) [b](data:text/html,x) [c](vbscript:x) [d](https://ok.example/a_(b)) [e](PLAN.md) [f](C:\\x\\y.sql)\n')
        self.assertEqual(tree["blocks"][0], {"t": "p", "spans": [{"t": "text", "v": "<script>alert(1)</script>"}]})
        links = [span for span in tree["blocks"][1]["spans"] if span["t"] == "a"]
        self.assertEqual([link["href"] for link in links], ["https://ok.example/a_(b)", "PLAN.md", "C:\\x\\y.sql"])
        self.assertNotIn("javascript", json.dumps(tree).replace('"v": "a"', ""))

    def test_the_gaps_of_the_markdown_tree(self) -> None:
        """Front-end rework, markdown gaps G1-G9 (proto/markdown.md)."""
        spans = mdtree.spans
        self.assertEqual(spans("Status: <not yet>"), [{"t": "text", "v": "Status: "}, {"t": "ph", "c": [{"t": "text", "v": "not yet"}]}])  # G1
        self.assertEqual(spans("a < b and c > d, x <= y, <- now")[0]["t"], "text")
        self.assertEqual(len(spans("a < b and c > d, x <= y, <- now")), 1)  # no placeholder in plain comparisons
        self.assertEqual(spans("RUNS/<ENV>/")[1], {"t": "ph", "c": [{"t": "text", "v": "ENV"}]})  # a gap in a path of the template
        self.assertEqual(spans("List<String>"), [{"t": "text", "v": "List<String>"}])  # inside a word: generic code, not a gap
        self.assertEqual(spans("<script>x</script>")[0], {"t": "text", "v": "<script>x</script>"})  # a tag of HTML stays text
        self.assertEqual(spans("[T1] done [E7]"), [{"t": "tag", "v": "T1"}, {"t": "text", "v": " done "}, {"t": "cite", "v": "E7"}])  # G2
        self.assertEqual(spans("see https://x.example/a_(b)).")[1], {"t": "a", "href": "https://x.example/a_(b)", "c": [{"t": "text", "v": "https://x.example/a_(b)"}]})  # G3
        self.assertEqual(spans("<https://x.example>")[0]["t"], "a")
        self.assertEqual(spans("about _8 minutes_ and snake_case_name"), [{"t": "text", "v": "about "}, {"t": "i", "c": [{"t": "text", "v": "8 minutes"}]}, {"t": "text", "v": " and snake_case_name"}])  # G4
        tree = mdtree.parse("# REQ: x\n\n- **Kind**: dev\n- **Status**: open\n\n## Risks\n\n## Risks\n\n## 2026-11-16 10:08 | Step 4\n\n- [ ] run it <- now\n- 2026-11-10: decided\n\n| a | b |\n|:-:|-:|\n| 1 | 2 |\n")["blocks"]
        self.assertEqual([block.get("id") for block in tree if block["t"] == "h"], ["req-x", "risks", "risks-2", "step-4"])  # G5
        self.assertEqual((tree[4]["date"], tree[4]["time"], tree[4]["spans"]), ("2026-11-16", "10:08", [{"t": "text", "v": "Step 4"}]))  # G6
        self.assertEqual((tree[1]["kind"], tree[1]["items"][0]["key"], tree[1]["items"][0]["value"]), ("props", "Kind", [{"t": "text", "v": "dev"}]))  # G7
        self.assertEqual((tree[5]["items"][0]["now"], tree[5]["items"][0]["spans"]), (True, [{"t": "text", "v": "run it"}]))  # G8
        self.assertEqual(tree[5]["items"][1]["date"], "2026-11-10")
        self.assertEqual((tree[6]["t"], tree[6]["align"]), ("table", ["center", "right"]))  # G9

    def test_the_zh_now_mark_of_the_template_is_read_as_now(self) -> None:  # the zh TODO template writes `← 现在`
        items = mdtree.parse("# TODO\n\n- [x] 一\n- [ ] 二 (files: DEV/a.sql) ← 现在\n")["blocks"][1]["items"]
        self.assertEqual((items[0].get("now", False), items[1]["now"]), (False, True))
        self.assertNotIn("现在", str(items[1]["spans"]))

    def test_names_with_underscores_stay_names(self) -> None:
        self.assertEqual(mdtree.spans("usp__load__orders and snake_case_name"), [{"t": "text", "v": "usp__load__orders and snake_case_name"}])

    def test_a_very_long_file_is_cut(self) -> None:
        self.assertTrue(mdtree.parse("line\n" * (mdtree.MAX_LINES + 5))["cut"])


class PictureServingTests(ServeCase):
    PNG = b"\x89PNG\r\n\x1a\nbytes"

    def test_evidence_pictures_of_an_environment_are_listed(self) -> None:
        shots = self.task / "TEST" / "evidence" / "DEV"
        shots.mkdir(parents=True)
        (shots / "run1-2.png").write_bytes(self.PNG)
        (shots / "run1-1.png").write_bytes(self.PNG)
        (shots / "note.txt").write_text("no", encoding="utf-8")
        self.assertEqual(taskdesk.evidence_pictures(self.task, "dev"), ["TEST/evidence/DEV/run1-1.png", "TEST/evidence/DEV/run1-2.png"])
        self.assertEqual(taskdesk.evidence_pictures(self.task, "UAT"), [])

    def test_a_picture_of_the_task_is_served_and_nothing_else(self) -> None:
        shots = self.task / "TEST" / "evidence" / "DEV"
        shots.mkdir(parents=True)
        (shots / "run1-1.png").write_bytes(self.PNG)
        (self.task / "secret.txt").write_text("no", encoding="utf-8")
        (self.task / "TEST" / "evil.png").symlink_to(self.root / "outside.png")
        (self.root / "outside.png").write_bytes(self.PNG)
        status, _data, headers = self.request("GET", "/file/job1/TEST/evidence/DEV/run1-1.png")
        self.assertEqual((status, headers["Content-Type"]), (200, "image/png"))
        for path in ("/file/job1/secret.txt", "/file/job1/TEST/evil.png", "/file/job1/..%2Fjob1%2FTEST%2Fevidence%2FDEV%2Frun1-1.png",
                     "/file/job1/TEST/evidence/DEV/missing.png", "/file/no_such_task/TEST/evidence/DEV/run1-1.png", "/file/job1/%2Fetc%2Fa.png"):
            self.assertEqual(self.request("GET", path)[0], 404, path)
        self.assertEqual(self.request("GET", "/file/job1/TEST/evidence/DEV/run1-1.png", host="evil.example")[0], 403)

    def test_a_saved_copy_takes_the_pictures_in(self) -> None:
        shots = self.task / "TEST" / "evidence" / "DEV"
        shots.mkdir(parents=True)
        (shots / "a.png").write_bytes(self.PNG)
        (self.task / "NOTE.md").write_text("# Note\n\n![shot](TEST/evidence/DEV/a.png)\n", encoding="utf-8")
        status, data, _headers = self.request("GET", "/snapshot/job1")
        self.assertEqual(status, 200)
        self.assertIn("data:image/png;base64,", data["text"])


class DeskTests(ServeCase):
    def test_the_page_of_a_task_with_its_documents(self) -> None:
        (self.task / "TODO.md").write_text("- [x] a\n- [ ] b\n", encoding="utf-8")
        (self.task / "IMPACT.md").write_text("# Impact\n", encoding="utf-8")
        desk = taskdesk.desk(self.root, "job1", ("approve-plan",))
        self.assertEqual([doc["name"] for doc in desk["docs"]][:3], ["TASK.md", "REQ.md", "PLAN.md"])
        self.assertIn("IMPACT.md", [doc["name"] for doc in desk["docs"]])
        self.assertEqual(desk["todo"], {"done": 1, "total": 2})
        self.assertEqual(desk["waiting_why"], "plan")
        self.assertEqual(desk["state"], "waiting")
        self.assertIn("held", desk)
        self.assertIn("approve-plan", [item["action"] for item in desk["actions"]])
        self.assertTrue(desk["history"])

    def test_a_self_check_round_is_not_listed_among_the_rounds_of_the_reviewer(self) -> None:
        from modules.task import taskreview

        with task_ops.locked(self.root, TASK) as data:
            rounds = taskreview.state_of(data)["rounds"]
            rounds.append({"number": 1, "task_round": data["round"], "kind": "self", "checkpoint": 1, "verdict": "PASS", "note": "read it", "started_at": "2026-12-02T00:00:00Z"})
            rounds.append({"number": 2, "task_round": data["round"], "ordinal": 1, "verdict": "FAIL", "digest": "x", "started_at": "2026-12-02T00:01:00Z"})
        found = taskdesk.reviews(self.root, TASK, task_ops.read(self.root, TASK))
        self.assertEqual([item["number"] for item in found["rounds"]], [2])

    def test_the_overview_leaves_out_what_is_still_the_templates_text(self) -> None:
        """1.7.38 (C11 T2-05): `Updated: <yyyy-mm-dd>` and the empty sections of a closed Q&A task were shown as if the agent had written them. The file is not changed."""
        text = ("# TASK: q\n\n- **Kind**: Q&A\n- **Updated**: <yyyy-mm-dd>\n- **Status**: <in progress / done>\n- **Doing now**: <one sentence>\n- **Next step**: ship it\n\n"
                "## Files to read\n\n<The files a new session should read>\n\n## Decided\n\n<What the user has decided>\n\n## Open questions\n\nnone\n\n## Answer\n\n1. Done <today>.\n\n```\n<kept in a code block>\n```\n")
        (self.task / "TASK.md").write_text(text, encoding="utf-8")
        shown = json.dumps(next(doc for doc in taskdesk.desk(self.root, "job1", ())["docs"] if doc["name"] == "TASK.md")["blocks"])
        for gone in ("yyyy-mm-dd", "in progress / done", "one sentence", "Files to read", "Decided", "new session should read", "has decided"):
            self.assertNotIn(gone, shown, gone)
        for kept in ("Kind", "Next step", "ship it", "Open questions", "Answer", "Done ", "kept in a code block"):
            self.assertIn(kept, shown, kept)
        self.assertIn('{"t": "ph", "c": [{"t": "text", "v": "today"}]}', shown, "a gap the agent left in its own words is kept, drawn as a placeholder (G1)")
        self.assertIn("<kept in a code block>", shown)
        self.assertEqual((self.task / "TASK.md").read_text(encoding="utf-8"), text, "the file is as the agent left it")
        self.assertEqual(task_ops.without_placeholders("# T\n\n## A\n\n## B\n\ntext\n"), "# T\n\n## A\n\n## B\n\ntext\n", "a section the author left empty stays")

    def test_autorun_on_is_offered_only_when_a_step_is_left_and_the_plan_is_approved(self) -> None:
        names = lambda: [item["action"] for item in taskdesk.desk(self.root, "job1", ("autorun on", "pause"))["actions"]]
        board = lambda: [item["action"] for row in taskboard.board_rows(self.root, False, served=("autorun on", "pause"))[0]["tasks"] for item in row["actions"]]
        self.assertNotIn("autorun on", names())  # no TODO.md: the engine refuses (autorun.need.todo)
        (self.task / "TODO.md").write_text("- [x] a\n", encoding="utf-8")
        self.assertNotIn("autorun on", names())  # every step ticked
        (self.task / "TODO.md").write_text("- [x] a\n- [ ] b\n", encoding="utf-8")
        self.assertNotIn("autorun on", names())  # the plan waits for approval (autorun.need.approval)
        self.assertNotIn("autorun on", board())
        self.ready()
        self.assertIn("autorun on", names())
        self.assertIn("autorun on", board())

    def test_the_intake_tab_puts_intake_md_first_and_names_the_originals_with_no_text(self) -> None:
        files = [{"path": path, "original": path.startswith("originals/"), "report": path.endswith(".convert.md")}
                 for path in ["a.md", "INTAKE.md", "b.csv", "originals/scan.pdf", "scan.convert.md", "originals/ok.docx", "ok.md", "ok.convert.md", "originals/sheet.xlsx", "sheet--s1.csv"]]
        self.assertEqual(taskdesk.unread_originals(files), ["scan.pdf"])
        self.assertEqual(taskdesk.unread_originals([]), [])
        from modules.task import intake

        folder = intake.req_dir(self.root, TASK)
        (folder / "originals").mkdir(parents=True)
        (folder / "originals" / "scan.pdf").write_bytes(b"x")
        (folder / "Z.md").write_text("z", encoding="utf-8")
        (folder / "INTAKE.md").write_text("i", encoding="utf-8")
        (self.task / "REQ.md").touch()
        view = taskdesk.desk(self.root, "job1")["intake"]
        self.assertEqual(view["files"][0]["path"], "INTAKE.md")
        self.assertEqual(view["unread"], ["scan.pdf"])

    def test_the_templates_placeholder_step_is_not_counted(self) -> None:
        (self.task / "TODO.md").write_text("# TODO\n\n- [ ] <step 1>\n", encoding="utf-8")
        self.assertEqual(taskdesk.desk(self.root, "job1")["todo"], {"done": 0, "total": 0})  # as the engine counts it (B63)

    def test_the_review_tab_has_every_round_with_its_answer_newest_first(self) -> None:
        from modules.task import taskreview, tasksnap

        self.assertEqual(taskdesk.desk(self.root, "job1")["review"]["rounds"], [])
        digest = tasksnap.results_digest(self.root, TASK)
        folder = self.task / "REVIEW"
        for number, text in ((1, "\ufeff# VERDICT: FAIL\n\n- `a.sql:3` wrong join\n"), (2, "VERDICT: PASS\n")):
            (folder / f"round-{number:03d}").mkdir(parents=True)
            (folder / f"round-{number:03d}" / "verdict.md").write_text(text, encoding="utf-8")
        (folder / "round-002" / "package.md").write_text("# Package\n", encoding="utf-8")
        with task_ops.locked(self.root, TASK) as data:
            review = taskreview.state_of(data)
            review["n"] = 1
            review["rounds"] += [
                {"number": 1, "task_round": data["round"], "ordinal": 1, "verdict": "FAIL", "digest": "an-older-version", "started_at": "2026-10-20T01:00:00+00:00"},
                {"number": 2, "task_round": data["round"], "ordinal": 2, "verdict": "PASS", "digest": digest, "started_at": "2026-10-20T02:00:00+00:00"},
                {"number": 3, "task_round": data["round"], "ordinal": 3, "verdict": "", "digest": digest, "started_at": "2026-10-20T03:00:00+00:00"},
            ]
        found = taskdesk.desk(self.root, "job1")["review"]
        self.assertEqual([item["number"] for item in found["rounds"]], [3, 2, 1])
        self.assertEqual((found["n"], found["passes"], found["pending"]), (1, 1, 3))
        by = {item["number"]: item for item in found["rounds"]}
        self.assertEqual((by[2]["current"], by[1]["current"]), (True, False))
        self.assertEqual(by[1]["answer"]["blocks"][0]["t"], "h", "the first heading is a heading, a BOM or not")
        self.assertIsNone(by[3]["answer"])
        self.assertEqual(by[2]["package"]["blocks"][0]["t"], "h")
        self.assertIsNone(by[1]["package"])

    def test_an_earlier_round_has_the_marks_of_its_own_checks_as_it_ended(self) -> None:
        from modules.task import taskreview

        with task_ops.locked(self.root, TASK) as data:
            data["rounds"] = [{"round": 1, "started_at": "", "plan": {}, "promote": {"state": "done"}, "branch": "b1", "dev": "", "diff_file": "", "plan_file": "", "files": [], "deletes": []}]
            data["round"] = 2
            review = taskreview.state_of(data)
            review["n"] = 3  # the person asked for more in round 2
            review["rounds"] += [
                {"number": 1, "task_round": 1, "verdict": "FAIL", "digest": "v1"},
                {"number": 2, "task_round": 1, "verdict": "PASS", "digest": "v2"},
                {"number": 3, "task_round": 1, "verdict": "PASS", "digest": "v2"},
            ]
            data["events"] = [{"at": "", "round": 1, "what": "review", "detail": "n=2"}, {"at": "", "round": 2, "what": "review-set", "detail": "2 -> 3"}]
        found = taskdesk.desk(self.root, "job1")
        self.assertEqual(found["rounds"][0]["marks"], {"n": 2, "states": ["pass", "pass"], "waived": False, "stamp": True})  # n of round 1, not n now
        self.assertEqual(found["stages"]["review"]["states"], ["todo"] * 3)  # the current round starts again
        self.assertEqual(task_ops.read(self.root, TASK)["round"], 2, "the marks of an earlier round write nothing")

    def test_the_n_of_an_earlier_round_comes_from_the_history(self) -> None:
        from modules.task import taskreview

        def n(events, number, now=5):
            return taskreview.n_of_round({"review": {"n": now}, "events": events}, number)

        marks = {"at": "", "what": "review"}
        self.assertEqual(n([dict(marks, round=1, detail="n=2")], 1), 2)  # set in the round itself
        self.assertEqual(n([dict(marks, round=1, detail="n=2"), dict(marks, round=2, what="review-set", detail="2 -> 4")], 1), 2)
        self.assertEqual(n([dict(marks, round=3, what="review-set", detail="1 -> 4")], 2), 1)  # only a later change: what it changed from
        self.assertEqual(n([dict(marks, round=3, detail="n=4")], 2), 5)  # a later prompt mark does not say what was before: n now
        self.assertEqual(n([], 1), 5)
        self.assertEqual(n([dict(marks, round=1, detail="round-001 PASS"), dict(marks, round=1, what="review-set", detail="x -> y")], 1), 5)  # a verdict line or a broken one is no change

    def test_the_server_sends_it_with_a_policy_that_keeps_it_from_talking_elsewhere(self) -> None:
        status, data, headers = self.request("GET", "/task/job1")
        self.assertEqual(status, 200)
        self.assertIn("connect-src 'self'", headers["Content-Security-Policy"])
        self.assertIn('"desk"', data["text"])
        self.assertEqual(self.request("GET", "/task/../../etc/passwd")[0], 404)
        self.assertEqual(self.request("GET", "/task/no_such_task")[0], 404)

    def test_a_saved_copy_is_one_file_with_no_buttons_and_no_way_to_talk_to_a_server(self) -> None:
        status, data, headers = self.request("GET", "/snapshot/job1")
        self.assertEqual(status, 200)
        self.assertIn("attachment", headers["Content-Disposition"])
        self.assertIn("job1-", headers["Content-Disposition"])
        page = data["text"]
        self.assertIn('"snapshot": true', page)
        self.assertIn("default-src 'none'", page)
        self.assertNotIn("connect-src", page)
        self.assertNotIn("const SERVE", page, "the script that calls the server is not in the copy")
        self.assertNotIn("X-Harness-Board", page)
        self.assertNotIn("--task job1", page, "the commands the buttons would copy are left out")
        self.assertNotIn(str(self.root), page, "no path of this computer")
        live = self.whole(self.request("GET", "/task/job1")[1]["text"])  # the page and the files it links
        self.assertIn("把任务页另存为 HTML", live, "the words of the copy are in the page's texts (the link is on the report page, F10)")
        report = (Path(__file__).resolve().parents[1] / "engine/modules/task/web/task.js").read_text(encoding="utf-8")
        self.assertIn('"/snapshot/" + encodeURIComponent(info.name)', report, "F10: the copy of the task page is saved from the top of its report (the report is the icon of the task page's head)")
        self.assertEqual(self.request("GET", "/snapshot/no_such_task")[0], 404)
        self.assertEqual(self.request("GET", "/snapshot/..%2F..%2Fetc")[0], 404)
        self.assertEqual(self.request("GET", "/snapshot/job1", host="evil.example")[0], 403)

    def test_the_page_asks_for_the_task_again(self) -> None:
        status, data, _headers = self.request("POST", "/api/desk", {"task": "job1"})
        self.assertEqual(status, 200)
        self.assertEqual(data["desk"]["name"], "job1")
        self.assertEqual(self.request("POST", "/api/desk", {"task": "nope"})[0], 404)

    def test_the_board_asks_for_its_rows_and_they_hold_the_closed_tasks_too(self) -> None:
        self.prompt("hello", session="s-done")
        self.new(name="done-one", kind="qa", session="s-done")
        task_ops.close(self.root, "done-one")
        status, data, _headers = self.request("POST", "/api/board", {})
        self.assertEqual(status, 200)
        rows = {row["name"]: row for row in data["rows"]}
        self.assertEqual((rows["job1"]["status"], rows["done-one"]["status"], data["hidden"]), ("open", "closed", 0))
        self.assertIsNotNone(rows["done-one"]["brief"])
        self.assertEqual(self.request("POST", "/api/board", {}, header=False)[0], 403)  # as every other request: the header is needed

    def test_a_paired_browser_archives_closed_tasks_from_the_page_and_nothing_else_does(self) -> None:
        import tempfile
        from pathlib import Path

        self.prompt("hello", session="s-arch")
        self.new(name="to-shelf", kind="qa", session="s-arch")
        task_ops.close(self.root, "to-shelf")
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        shelf = Path(holder.name) / "shelf"
        asked = {"tasks": ["to-shelf"], "to": str(shelf), "step": "preview"}
        self.assertEqual(self.request("POST", "/api/archive", asked)[0], 403)  # not paired
        cookie = self.pair()
        status, data, _headers = self.request("POST", "/api/archive", asked, cookie=cookie)
        self.assertEqual((status, [item["name"] for item in data["result"]["would_move"]]), (200, ["to-shelf"]))
        self.assertFalse(shelf.exists())  # a look moves nothing
        self.assertEqual(self.request("POST", "/api/archive", {"tasks": ["job1"], "to": str(shelf), "step": "act"}, cookie=cookie)[0], 409)  # an open task stays
        self.assertEqual(self.request("POST", "/api/archive", {"tasks": [], "to": str(shelf)}, cookie=cookie)[0], 409)
        status, data, _headers = self.request("POST", "/api/archive", {**asked, "step": "act", "remember": True}, cookie=cookie)
        self.assertEqual((status, data["result"]["archived"]), (200, ["to-shelf"]))
        self.assertTrue((shelf / "to-shelf" / ".task").is_dir())
        rows = {row["name"] for row in self.request("POST", "/api/board", {})[1]["rows"]}
        self.assertNotIn("to-shelf", rows)
        self.assertEqual(self.request("POST", "/api/board", {})[1]["archive_to"], str(shelf.resolve()))

    def fill_req(self, req) -> None:
        """REQ.md with every line of the template written (a line that is still `<...>` keeps the confirm button away, 1.7.22)."""
        lines = [("Stop the nightly load from failing." if task_ops._PLACEHOLDER.match(line.strip()) else line) for line in req.read_text(encoding="utf-8").splitlines()]
        req.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def test_the_person_confirms_the_requirement_on_the_page_and_the_harness_fills_the_line(self) -> None:
        import hashlib

        from modules.task import taskreview

        names = lambda: [item["action"] for item in taskdesk.desk(self.root, "job1", ("confirm-req", "pause"))["actions"]]
        req = self.task / "REQ.md"
        self.assertEqual(task_ops.req_state(self.root, TASK), "unwritten")
        self.assertNotIn("confirm-req", names())  # the template is still empty: nothing to confirm
        self.fill_req(req)
        self.assertEqual(task_ops.req_state(self.root, TASK), "open")
        self.assertEqual(names()[0], "confirm-req")
        body = {"action": "confirm-req", "task": TASK}
        self.assertEqual(self.request("POST", "/api/act", {**body, "step": "preview"})[0], 403)  # not paired
        cookie = self.pair()
        status, data, _ = self.request("POST", "/api/act", {**body, "step": "preview"}, cookie=cookie)
        self.assertEqual(status, 200, data)
        code = hashlib.sha256(req.read_bytes()).hexdigest()[:6]
        self.assertIn(code[:6].upper(), data["result"]["ask"])
        self.assertEqual(task_ops.req_state(self.root, TASK), "open")  # a look confirms nothing
        self.assertEqual(self.request("POST", "/api/act", {**body, "code": "00000000"}, cookie=cookie)[0], 409)
        self.assertEqual(self.request("POST", "/api/act", {**body, "code": code}, cookie=cookie)[0], 200)
        self.assertTrue(taskreview.req_confirmed(self.root, TASK))
        self.assertRegex(req.read_text(encoding="utf-8"), r"(confirmed|已确认) \d{4}-\d{2}-\d{2}")
        self.assertNotIn("confirm-req", names())
        self.assertIn("confirm-req", [event["what"] for event in self.data()["events"]])

    def test_a_requirement_with_template_text_left_offers_no_confirm_in_any_tier(self) -> None:
        names = lambda: [item["action"] for item in taskdesk.desk(self.root, "job1", ("confirm-req", "pause"))["actions"]]
        req = self.task / "REQ.md"
        self.fill_req(req)
        text = req.read_text(encoding="utf-8")
        self.assertEqual(task_ops.req_state(self.root, TASK), "open")
        self.assertEqual(names()[0], "confirm-req")  # all written: offered
        req.write_text(text + "\n## Extra\n\n- [R9] <ENV>: <what is wanted>\n", encoding="utf-8")
        self.assertGreater(task_ops.req_placeholders(self.root, TASK), 0)
        self.assertNotIn("confirm-req", names())  # one line is still the template's: nothing to confirm yet
        self.assertEqual(taskdesk.desk(self.root, "job1", ("confirm-req", "pause"))["req_sections"], ["Extra"])

    def test_a_written_requirement_is_offered_once_and_waits_since_it_was_written(self) -> None:
        import os
        from datetime import datetime, timezone

        from modules.task import tasklife

        req = self.task / "REQ.md"
        self.fill_req(req)
        (self.task / "PLAN.md").unlink(missing_ok=True)  # no plan yet: the requirement is what it waits for
        with task_ops.locked(self.root, TASK) as data:
            data["tier"], data["updated_at"] = "full", "2026-01-01T00:00:00+00:00"  # the task was opened long before the agent wrote the requirement
        os.utime(req, (1_800_000_000, 1_800_000_000))
        found = tasklife.waiting(self.root, TASK, self.data())
        self.assertEqual(found["why"], "req")
        self.assertEqual(found["since"], datetime.fromtimestamp(1_800_000_000, timezone.utc).isoformat())
        names = [item["action"] for item in taskdesk.desk(self.root, "job1", ("confirm-req", "pause"))["actions"]]
        self.assertEqual(names.count("confirm-req"), 1)

    def test_a_confirmed_requirement_with_no_plan_gives_the_message_to_send(self) -> None:
        import hashlib
        import io

        (self.task / "PLAN.md").unlink(missing_ok=True)
        req = self.task / "REQ.md"
        self.fill_req(req)
        code = hashlib.sha256(req.read_bytes()).hexdigest()[:6]
        task_ops.confirm_req(self.root, TASK, reader=lambda _prompt: code, interactive=True, out=io.StringIO())
        desk = taskdesk.desk(self.root, "job1", ("confirm-req", "pause"))
        self.assertEqual(desk["waiting_why"], "go-req")
        self.assertNotIn("confirm-req", [item["action"] for item in desk["actions"]])

    def test_a_run_handed_to_the_person_is_on_the_page(self) -> None:
        from modules.task import tasklife

        self.assertIsNone(taskdesk.desk(self.root, "job1")["handoff"])
        tasklife.handoff(self.root, TASK, "run", "DEV", "run the job and count the rows")
        desk = taskdesk.desk(self.root, "job1")
        self.assertEqual(desk["handoff"], {"what": "run", "env": "DEV", "detail": "run the job and count the rows"})

    def test_a_requirement_changed_while_the_person_confirms_is_not_confirmed(self) -> None:
        req = self.task / "REQ.md"
        self.fill_req(req)

        def reader(_asked: str) -> str:  # the person types the right code of the version they read; then the agent edits the file
            import hashlib

            code = hashlib.sha256(req.read_bytes()).hexdigest()[:6]
            req.write_text(req.read_text(encoding="utf-8") + "\nMore.\n", encoding="utf-8")
            return code

        with self.assertRaises(CommandError) as raised:
            task_ops.confirm_req(self.root, TASK, reader=reader, interactive=True, out=io.StringIO())
        self.assertEqual(str(raised.exception), messages.text("req.changed"))
        self.assertEqual(task_ops.req_state(self.root, TASK), "open")

    def test_a_paired_browser_closes_a_task_from_the_page_and_the_agent_is_told_to_ask_first(self) -> None:
        self.assertEqual(self.request("POST", "/api/close", {"task": "job1"})[0], 403)  # not paired
        self.assertIn("close", [item["action"] for item in taskdesk.desk(self.root, "job1", ("close", "pause"))["actions"]])
        cookie = self.pair()
        self.assertEqual(self.request("POST", "/api/close", {"task": "nope"}, cookie=cookie)[0], 409)
        status, data, _headers = self.request("POST", "/api/close", {"task": "job1"}, cookie=cookie)
        self.assertEqual((status, data["result"]["status"]), (200, "closed"))
        self.assertEqual(self.data()["status"], "closed")
        self.assertEqual(self.data()["events"][-1]["detail"], messages.text("serve.close.reason"))
        self.assertNotIn("close", [item["action"] for item in taskdesk.desk(self.root, "job1", ("close",))["actions"]])  # a closed task offers none
        self.assertTrue(any(row["name"] == "job1" and row["status"] == "closed" for row in self.request("POST", "/api/board", {})[1]["rows"]))

    def test_the_step_of_a_task_without_a_plan_says_to_ask_the_user_before_closing(self) -> None:
        with task_ops.locked(self.root, TASK) as data:
            data["plan"] = {}
        (self.task / "PLAN.md").unlink()
        said = task_ops.next_step(self.root, TASK, self.data())
        self.assertIn("task close", said)
        self.assertTrue("whether to close" in said or "是否关闭" in said)

    def test_the_agent_is_told_the_address_of_the_page_while_the_board_runs(self) -> None:
        context = self.context(self.prompt("go on"))
        self.assertIn(f"http://127.0.0.1:{self.port}/task/job1", context)
        self.stop()
        self.assertNotIn("/task/job1", self.context(self.prompt("go on")))

    def test_the_next_step_of_a_task_that_waits_for_its_plan_gives_the_file_not_the_page(self) -> None:
        nxt = self.run_cli("task", "status", "--task", TASK)["next"]  # 1.9.19: the agent no longer gives the page address unasked
        self.assertNotIn("/task/job1", nxt)
        self.assertIn("PLAN.md", nxt)

    def test_every_action_is_on_the_page_by_default(self) -> None:
        self.assertEqual(sorted(boardserve_actions(self.root)), sorted(["pause", "resume", "approve-plan", "approve-promote", "review extend", "review waive", "review dismiss", "review set", "test runner", "task allow", "task link", "approve-action", "dismiss action", "autorun on", "recover", "archive", "close", "accept", "confirm-req", "reopen"]))


    def test_a_page_action_is_one_line_with_a_tag_and_the_session_note_follows_the_language(self) -> None:
        with task_ops.locked(self.root, TASK) as data:
            task_ops.note(data, "pause")
            task_ops.note(data, "board", "pause")
            task_ops.note(data, "start", "会话 abc-123")
        found = taskdesk.desk(self.root, "job1", ())["history"]
        self.assertEqual([item["what"] for item in found[:2]], ["start", "pause"])
        self.assertEqual(found[1]["via"], "board")
        self.assertEqual(found[0]["detail"], "会话 abc-123" if messages.language() == "zh" else "session abc-123")
        self.assertNotIn("board", [item["what"] for item in found])

    def test_the_decisions_and_the_verdicts_stand_out_in_the_history(self) -> None:
        with task_ops.locked(self.root, TASK) as data:
            data["events"] = []
            for what, detail in (("confirm-req", ""), ("approve-plan", ""), ("review", "n=2"), ("review", "round-001 FAIL"), ("review", "round-002 PASS"), ("review", "round-003 PASS invalid"), ("approve-promote", ""), ("pause", "")):
                task_ops.note(data, what, detail)
        found = taskdesk.desk(self.root, "job1", ())["history"]
        self.assertEqual([item["mark"] for item in reversed(found)], ["good", "good", "", "bad", "good", "bad", "good", ""])
        passed, failed = found[5]["label"], found[4]["label"]
        self.assertEqual((failed, found[3]["label"]), (messages.text("event.review.fail"), messages.text("event.review.pass")))
        self.assertEqual(passed, messages.text("event.review"))  # the number of checks wanted is no verdict
        self.assertEqual(found[3]["detail"], "round-002 PASS")

    def test_a_promote_record_that_is_not_complete_is_refused_in_words(self) -> None:
        with task_ops.locked(self.root, TASK) as data:
            data["promote"] = {"state": "partial"}
        with self.assertRaises(CommandError) as raised:
            task_ops.recover(self.root, TASK, reader=lambda _prompt: "x", interactive=True, out=io.StringIO())
        self.assertIn("job1", str(raised.exception))
        self.assertNotIn("plan_sha256", str(raised.exception))

    def test_a_decision_on_the_checks_and_a_recovery_leave_the_same_mark(self) -> None:
        from modules.task import taskreview, tasksnap

        code = (tasksnap.results_digest(self.root, TASK) or "0" * 64)[:6]
        taskreview.extend(self.root, TASK, 2, reader=lambda _prompt: code, interactive=True, out=io.StringIO())
        self.assertEqual(self.data()["waiting"]["why"], "go-review")  # the plan of this case is not approved: it would be named first
        self.prompt("go on")
        with task_ops.locked(self.root, TASK) as data:
            data["promote"] = {"state": "partial", "plan_sha256": "ab" * 32, "branch": "feature/job1", "recovery": [], "recovery_steps": []}
        task_ops.recover(self.root, TASK, reader=lambda _prompt: "ababab", interactive=True, out=io.StringIO())
        self.assertEqual(self.data()["waiting"]["why"], "go-recover")

    def test_an_approval_leaves_a_mark_until_the_next_prompt_and_the_page_says_what_to_tell_the_agent(self) -> None:
        confirm_requirement(self.root, TASK)
        digest = tasks.plan_digest(self.root, TASK)
        task_ops.approve_plan(self.root, TASK, reader=lambda _prompt: digest[:6], interactive=True, out=io.StringIO())
        desk = taskdesk.desk(self.root, "job1", ())
        self.assertEqual((desk["waiting_why"], [item["action"] for item in desk["actions"]]), ("go-plan", ["pause"]))  # no button is the point: the word is to the agent
        self.assertEqual(self.data()["waiting"]["why"], "go-plan")
        self.prompt("go on")  # the person told the agent: the mark goes
        self.assertIsNone(self.data()["waiting"])
        self.assertEqual(taskdesk.desk(self.root, "job1", ())["waiting_why"], "")

    def test_the_plan_tab_knows_when_the_plan_was_approved_and_whether_it_changed_since(self) -> None:
        self.assertEqual(taskdesk.desk(self.root, "job1", ())["plan_approval"], {"approved": False, "at": "", "code": "", "changed": False})
        confirm_requirement(self.root, TASK)
        digest = tasks.plan_digest(self.root, TASK)
        task_ops.approve_plan(self.root, TASK, reader=lambda _prompt: digest[:6], interactive=True, out=io.StringIO())
        found = taskdesk.desk(self.root, "job1", ())["plan_approval"]
        self.assertEqual((found["approved"], found["code"], found["changed"]), (True, approval.code_of(digest), False))
        self.assertEqual(found["at"], self.data()["plan"]["approved_at"])
        (self.task / "PLAN.md").write_text((self.task / "PLAN.md").read_text(encoding="utf-8") + "\nOne more step.\n", encoding="utf-8")
        found = taskdesk.desk(self.root, "job1", ())["plan_approval"]
        self.assertEqual((found["approved"], found["changed"]), (True, True))

    def test_the_requirement_tab_knows_when_it_was_confirmed_with_which_code_and_whether_it_changed(self) -> None:
        """1.8.16: the same green line as the Plan tab."""
        self.assertEqual(taskdesk.desk(self.root, "job1", ())["req_approval"], {"approved": False, "at": "", "code": "", "changed": False, "again": False, "round": 1, "was_round": 0, "was_at": "", "was_code": ""})
        confirm_requirement(self.root, TASK)
        typed = next(event["detail"] for event in reversed(self.data()["events"]) if event["what"] == "confirm-req")  # the start of the sha256 the person typed
        found = taskdesk.desk(self.root, "job1", ())["req_approval"]
        self.assertEqual((found["approved"], found["code"], found["changed"]), (True, approval.code_of(typed), False))
        self.assertEqual(found["at"], self.data()["req"]["confirmed_at"])
        text = (self.task / "REQ.md").read_text(encoding="utf-8")
        (self.task / "REQ.md").write_text(text.replace("## Done when", "## Done when\n\n- One more thing.\n", 1) if "## Done when" in text else text + "\n## Done when\n\n- One more thing.\n", encoding="utf-8")
        self.assertTrue(taskdesk.desk(self.root, "job1", ())["req_approval"]["changed"])

    def test_the_changes_tab_says_when_the_work_was_written_back_and_with_which_code(self) -> None:
        self.assertIsNone(taskdesk.promote_stamp({"promote": {"state": "dry_run"}}))
        found = taskdesk.promote_stamp({"promote": {"state": "done", "at": "2026-11-20T10:00:00+00:00", "branch": "feature/x", "approved_at": "2026-11-20T09:00:00+00:00", "approved_plan_sha256": "abcdef0123"}})
        self.assertEqual(found, {"state": "done", "at": "2026-11-20T10:00:00+00:00", "branch": "feature/x", "approved_at": "2026-11-20T09:00:00+00:00", "code": "ABCDEF"})
        self.assertEqual(taskdesk.promote_stamp({"promote": {"state": "partial", "branch": "b"}})["code"], "")

    def test_a_server_script_carries_the_calls_that_named_it(self) -> None:
        from core import calls

        script = self.task / "DEV" / "_server" / "load_rows.sql"
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text("select 1\n", encoding="utf-8")
        (self.task / "DEV" / "_server" / "other.sql").write_text("select 2\n", encoding="utf-8")
        calls.note(self.root, TASK, "sqlcmd -S dev-db -i DEV/_server/load_rows.sql", "sqlserver", "DEV", "write", "approved", "Q7K2ZD")
        calls.note(self.root, TASK, "sqlcmd -S dev-db -i DEV/_server/not_load_rows.sql", "sqlserver", "DEV", "write", "plan")
        calls.note(self.root, TASK, "sqlcmd -S dev-db -Q select", "sqlserver", "DEV", "read", "allow")
        rows = {item["path"]: item for item in taskdesk.desk(self.root, "job1", ())["scripts"]["dev"]}
        self.assertEqual([(run["env"], run["how"], run["code"]) for run in rows["DEV/_server/load_rows.sql"]["runs"]], [("DEV", "approved", "Q7K2ZD")])
        self.assertEqual(rows["DEV/_server/other.sql"]["runs"], [])


def boardserve_actions(root):
    from modules.task import boardserve

    return boardserve.settings(root)["actions"]



class CommentTests(unittest.TestCase):
    def test_a_comment_line_is_not_shown_but_stays_in_code(self) -> None:
        found = mdtree.parse("# LOG\n\n<!-- New entries go here -->\n\n```html\n<!-- kept -->\n```\n")["blocks"]
        self.assertEqual([block["t"] for block in found], ["h", "code"])
        self.assertIn("<!-- kept -->", found[1]["text"])


if __name__ == "__main__":
    unittest.main()
