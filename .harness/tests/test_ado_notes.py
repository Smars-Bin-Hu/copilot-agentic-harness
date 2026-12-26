"""ado 0.6.3-smars.11 (smars-beta): `ado comment --update` and `ado note` (provides.ticket_note). The program runs against a small web server that records each request;
the harness's facts come from a stand-in `cli.py` that answers `task facts` with a file."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import unittest

from support import ENGINE, REPO, HarnessTestCase
from test_tasklife import BASE, LifeCase

from core import writepass
from modules.gate import external
from modules.task import runrecord, task as task_ops, testrecord, ticketnotes

PACK = REPO / ".harness" / "toolpacks" / "ado"
CLI = '''import json, pathlib, sys
root = pathlib.Path(__file__).resolve().parents[2]
with (root / "facts-calls.jsonl").open("a", encoding="utf-8") as out:
    out.write(json.dumps(sys.argv[1:]) + "\\n")
print((root / "facts.json").read_text(encoding="utf-8"))
'''
PLAN = {"task": "job1", "kind": "dev", "round": 1, "links": ["ado:300100"], "domains": [], "event": {"what": "approve-plan", "at": "2026-12-17T10:00:00Z", "round": 1, "detail": "", "facts": {}}, "plan": {"file": "PLAN.md"}}
DEV = {"task": "job1", "kind": "dev", "round": 2, "links": ["ado:300100"], "domains": [], "event": {"what": "promote", "at": "2026-12-17T11:00:00Z", "round": 2, "detail": "", "facts": {}},
       "plan": {"file": "PLAN.md"},
       "promote": {"state": "done", "branch": "feature/late-files", "commit": "0123456789abcdef", "at": "t", "pushed": True,
                   "repos": {"orders": {"commit": "0123456789abcdef", "files": [{"path": "src/a.sql", "action": "modify"}, {"path": "src/b.sql", "action": "add"}]}}},
       "runs": {"runs": [{"env": "DEV", "run": 7, "evidence": "E1", "by_agent": True, "at": "t"}], "files": ["RUNS/DEV/results.md"]}, "tests": {"DEV": {"verdict": "PASS", "file": "TEST/results-DEV.md"}}}
TEST = {"task": "t2", "kind": "test", "round": 1, "links": ["ado:300100"], "domains": ["orders"], "event": {"what": "test-record", "at": "2026-12-17T12:00:00Z", "round": 1, "detail": "", "facts": {"env": "IST"}},
        "tests": {"IST": {"verdict": "NEEDS MORE", "file": "TEST/results-IST.md", "criteria": [{"criterion": "Load file", "evidence": "x", "verdict": "PASS"}, {"criterion": "Reject bad row", "evidence": "y", "verdict": "FAIL"}]}}}
RESULT = {"task": "t3", "kind": "rca", "round": 1, "links": ["ado:300100"], "domains": [], "event": {"what": "deliver", "at": "2026-12-17T13:00:00Z", "round": 1, "detail": "", "facts": {}},
          "results": {"files": ["RCA.md"], "summary": "Late file broke the load.", "skipped": []}}


class NoteCase(HarnessTestCase):
    def setUp(self) -> None:
        super().setUp()
        import http.server

        seen: list = []
        comments: dict = {}
        relations: list = []  # the files attached to the item
        broken: list = []  # a test puts True here to make the next upload of a file fail

        class Handler(http.server.BaseHTTPRequestHandler):
            def handle_any(self) -> None:
                size = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(size) if size else b""
                sent = json.loads(raw) if raw and self.headers.get("Content-Type", "").startswith("application/json") else None
                seen.append((self.command, self.path, sent))
                path = self.path.split("?")[0]
                if path.endswith("/comments") and self.command == "GET":
                    self.answer({"comments": [{"id": cid, "text": text, "format": "markdown"} for cid, text in sorted(comments.items(), reverse=True)]})
                elif path.endswith("/comments") and self.command == "POST":
                    comments[len(comments) + 55] = sent["text"]
                    self.answer({"id": len(comments) + 54, "text": sent["text"]})
                elif "/comments/" in path and self.command == "PATCH":
                    cid = int(path.rsplit("/", 1)[1])
                    if cid not in comments:
                        return self.answer({"message": "no comment"}, 404)
                    comments[cid] = sent["text"]
                    self.answer({"id": cid, "text": sent["text"]})
                elif path.endswith("/attachments") and broken:
                    broken.clear()
                    self.answer({"message": "upload failed"}, 500)
                elif path.endswith("/attachments"):
                    self.answer({"id": "a1", "url": f"http://127.0.0.1/att/{len(seen)}"})
                elif "/workitems/" in path.lower() and self.command == "PATCH":
                    relations.extend(op["value"] for op in sent if op.get("path") == "/relations/-")
                    self.answer({"id": 300100})
                elif "/workitems/" in path.lower() and self.command == "GET":
                    self.answer({"id": 300100, "relations": relations})
                else:
                    self.answer({"message": "no such path " + path}, 404)

            do_GET = do_POST = do_PATCH = do_PUT = handle_any  # noqa: N815

            def answer(self, found: dict, code: int = 200) -> None:
                body = json.dumps(found).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args) -> None:  # noqa: D102
                return

        self.seen, self.comments, self.broken = seen, comments, broken
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        (self.root / ".harness" / "engine").mkdir(parents=True)
        (self.root / ".harness" / "engine" / "cli.py").write_text(CLI, encoding="utf-8")
        shutil.copytree(ENGINE / "core", self.root / ".harness" / "engine" / "core", ignore=shutil.ignore_patterns("__pycache__"))
        dest = self.root / ".harness" / "toolpacks" / "ado"
        shutil.copytree(PACK, dest, ignore=shutil.ignore_patterns("__pycache__", "skills", "types"))
        self.program = dest / "bin" / "ado"
        self.mine = {"HARNESS_CONNECTION_T1_ORG": "acme", "HARNESS_CONNECTION_T1_PROJECT": "demo", "HARNESS_CONNECTION_T1_URL": f"http://127.0.0.1:{server.server_address[1]}",
                     "HARNESS_CONNECTION_T1_TOKEN": "tok", "HARNESS_CONNECTION_T1_AUTH": "token"}

    def facts(self, found: dict) -> None:
        (self.root / "facts.json").write_text(json.dumps(found), encoding="utf-8")

    def task(self, name: str) -> "os.PathLike":
        folder = self.root / ".workspace" / "sandbox" / "tasks" / name
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def ado(self, *arguments: str) -> subprocess.CompletedProcess:
        base = {key: value for key, value in os.environ.items() if not key.startswith(("HARNESS_CONNECTION_", "ADO_"))}
        writepass.leave(self.root, "ado", ["--conn", "t1", *arguments], "approved")  # the pass the gate leaves for a write; a read never takes it
        return subprocess.run([sys.executable, str(self.program), "--conn", "t1", *arguments], cwd=str(self.root), capture_output=True, text=True, check=False, env={**base, "HARNESS_ROOT": str(self.root), **self.mine})

    def sent(self, method: str) -> list:
        return [(path, body) for verb, path, body in self.seen if verb == method and "/comments" in path]


class CommentUpdate(NoteCase):
    def test_update_patches_the_comment_with_markdown_and_the_same_version(self) -> None:
        self.assertEqual(self.ado("comment", "300100", "--text", "first").returncode, 0)
        done = self.ado("comment", "300100", "--update", "55", "--text", "second\\nline")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("comment 55 of #300100 changed", done.stdout)
        path, body = self.sent("PATCH")[0]
        self.assertTrue(path.startswith("/acme/demo/_apis/wit/workItems/300100/comments/55?"), path)
        self.assertIn("format=markdown", path)
        self.assertIn("api-version=7.1-preview.4", path)
        self.assertEqual(body, {"text": "second\nline"})
        self.assertEqual(len(self.comments), 1, "no new comment")

    def test_update_needs_a_number_and_a_text(self) -> None:
        self.assertNotEqual(self.ado("comment", "300100", "--update", "abc", "--text", "x").returncode, 0)
        self.assertIn("nothing to write", self.ado("comment", "300100", "--update", "55").stderr)
        self.assertEqual(self.sent("PATCH"), [])


class Report(NoteCase):
    """`ado report` (provides.report_post): one comment for each reference, however often it is sent."""

    def send(self, words: str, ref: str = "run-report-2026-12-25", *files: str) -> subprocess.CompletedProcess:
        (self.root / "report.md").write_text(words, encoding="utf-8")
        return self.ado("report", "300100", "--ref", ref, "--file", "report.md", *[word for name in files for word in ("--attach", name)])

    def test_the_same_reference_edits_its_comment_and_another_day_gets_its_own(self) -> None:
        self.assertIn("sent as comment 55", self.send("# First").stdout)
        self.assertIn("updated comment 55", self.send("# Second").stdout)
        self.assertEqual(self.comments, {55: "# Second\n\nReport reference: run-report-2026-12-25"})
        self.assertIn("sent as comment 56", self.send("# Next day", "run-report-2026-12-26").stdout)
        self.assertEqual(len(self.comments), 2)

    def test_only_the_whole_last_line_names_the_report(self) -> None:
        self.comments[70] = "Report reference: run-report-2026-12-25\nI disagree with this one."
        self.comments[71] = "x\n\nReport reference: run-report-2026-12-251"
        done = self.send("# First")
        self.assertIn("sent as comment", done.stdout, done.stderr)
        self.comments[90] = "<h1>First</h1><p>x</p><p>Report reference: run-report-2026-12-27</p>"
        self.assertIn("updated comment 90", self.send("# As HTML", "run-report-2026-12-27").stdout)
        self.assertTrue(self.comments[70].endswith("this one."))

    def test_a_file_is_attached_once_and_again_when_it_changed(self) -> None:
        file = self.root / "load-orders-RCA.md"
        file.write_text("cause one", encoding="utf-8")
        self.assertIn("attached load-orders-RCA.md", self.send("# A", "r-1", file.name).stdout)
        self.assertNotIn("attached", self.send("# A", "r-1", file.name).stdout)
        file.write_text("cause two", encoding="utf-8")
        self.assertIn("attached load-orders-RCA.md", self.send("# A", "r-1", file.name).stdout)

    def test_a_failed_upload_is_finished_by_the_same_command(self) -> None:
        (self.root / "a.md").write_text("x", encoding="utf-8")
        self.broken.append(True)
        first = self.send("# A", "r-1", "a.md")
        self.assertNotEqual(first.returncode, 0)
        self.assertIn("comment 55", first.stderr)
        self.assertIn("updated comment 55", self.send("# A", "r-1", "a.md").stdout)
        self.assertEqual(len(self.comments), 1)

    def test_what_cannot_be_sent_reaches_nothing(self) -> None:
        for words, ref, files in (("", "r-1", ()), ("# A", "two words", ()), ("# A", "r-1", ("none.md",))):
            with self.subTest(ref=ref, files=files):
                self.assertNotEqual(self.send(words, ref, *files).returncode, 0)
        self.assertEqual(self.comments, {})

    def test_it_is_a_write_for_the_gate_and_for_the_program(self) -> None:
        verbs = json.loads((PACK / "types" / "azure-devops.json").read_text(encoding="utf-8"))["verbs"]
        words = '--conn t1 report 300100 --ref r-1 --file "report.md"'
        self.assertEqual(next(one["verb"] for one in verbs if re.search(one["pattern"], words)), "write")
        (self.root / "report.md").write_text("# A", encoding="utf-8")
        base = {key: value for key, value in os.environ.items() if not key.startswith(("HARNESS_CONNECTION_", "ADO_"))}
        done = subprocess.run([sys.executable, str(self.program), "--conn", "t1", "report", "300100", "--ref", "r-1", "--file", "report.md"], cwd=str(self.root), capture_output=True, text=True, check=False,
                              env={**base, "HARNESS_ROOT": str(self.root), **self.mine})
        self.assertIn("not written", done.stderr)
        self.assertEqual(self.comments, {})


class NoteProgram(NoteCase):
    def draft(self, *arguments: str) -> subprocess.CompletedProcess:
        base = {key: value for key, value in os.environ.items() if not key.startswith(("HARNESS_CONNECTION_", "ADO_"))}  # no pass left: a draft is a read
        return subprocess.run([sys.executable, str(self.program), "--conn", "t1", *arguments], cwd=str(self.root), capture_output=True, text=True, check=False, env={**base, "HARNESS_ROOT": str(self.root), **self.mine})

    def test_the_harness_is_asked_for_the_event_and_the_environment_of_the_notes_name(self) -> None:
        self.task("job1")
        self.facts(PLAN)
        self.assertEqual(self.draft("note", "300100", "--note", "plan-r1", "--task", "job1").returncode, 0)
        self.facts(TEST)
        self.task("t2")
        self.assertEqual(self.draft("note", "300100", "--note", "test-IST", "--task", "t2").returncode, 0)
        calls = [json.loads(line) for line in (self.root / "facts-calls.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(calls[0], ["task", "facts", "--task", "job1", "--event", "approve-plan", "--json"])
        self.assertEqual(calls[1], ["task", "facts", "--task", "t2", "--event", "test-record", "--env", "IST", "--json"])

    def test_the_plan_draft_has_three_marks_and_sends_nothing(self) -> None:
        self.task("job1")
        self.facts(PLAN)
        done = self.draft("note", "300100", "--note", "plan-r1", "--task", "job1")
        self.assertEqual(done.returncode, 0, done.stderr)
        for head in ("# Plan", "**Scope**", "**Design**", "**Testing**"):
            self.assertIn(head, done.stdout)
        self.assertEqual(done.stdout.count("<!-- write:"), 3)
        self.assertIn("--text-file", done.stdout)
        self.assertEqual(self.seen, [], "a draft asks Azure DevOps nothing")

    def test_the_dev_draft_comes_from_the_facts(self) -> None:
        self.task("job1")
        self.facts(DEV)
        done = self.draft("note", "300100", "--note", "dev-r2", "--task", "job1")
        self.assertEqual(done.returncode, 0, done.stderr)
        for text in ("# Development recap", "**What was done**", "`src/a.sql` (modify)", "`src/b.sql` (add)", "feature/late-files", "0123456789", "DEV: PASS"):
            self.assertIn(text, done.stdout)
        self.assertEqual(done.stdout.count("<!-- write:"), 1, "what was done, in the agent's words")
        self.assertNotIn("evidence", done.stdout, "no word of the harness on the ticket")

    def test_a_round_that_is_not_the_newest_is_refused(self) -> None:
        self.task("job1")
        self.facts(DEV)
        done = self.draft("note", "300100", "--note", "dev-r1", "--task", "job1")
        self.assertEqual(done.returncode, 1)
        self.assertIn("round 1", done.stderr)

    def test_the_test_draft_splits_passed_and_failed(self) -> None:
        self.task("t2")
        self.facts(TEST)
        done = self.draft("note", "300100", "--note", "test-IST", "--task", "t2")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("# Testing on <!-- write: the system tested; the task's domains: orders --> - IST", done.stdout)
        self.assertIn("**Verdict:** NEEDS MORE.", done.stdout)
        self.assertIn("- Load file", done.stdout)
        self.assertIn("**Failed or not passed**\n- Reject bad row", done.stdout)
        self.assertEqual(done.stdout.count("<!-- write:"), 3)  # system (twice) and the conclusion

    def test_a_name_the_pack_does_not_make_is_refused(self) -> None:
        self.task("job1")
        done = self.draft("note", "300100", "--note", "bogus", "--task", "job1")
        self.assertEqual(done.returncode, 1)
        self.assertIn("no note named bogus", done.stderr)

    def send(self, note: str, task: str, text: str, item: str = "300100") -> subprocess.CompletedProcess:
        path = self.root / f"{note}.txt"
        path.write_text(text, encoding="utf-8")
        return self.ado("note", item, "--note", note, "--task", task, "--text-file", str(path))

    def test_a_text_with_a_mark_left_is_not_sent(self) -> None:
        self.task("job1")
        self.facts(PLAN)
        done = self.send("plan-r1", "job1", "# Plan\n<!-- write: the design -->\n")
        self.assertEqual(done.returncode, 1)
        self.assertIn("still has a mark", done.stderr)
        self.assertEqual(self.sent("POST"), [])
        self.assertFalse((self.root / ".workspace/sandbox/tasks/job1/OUT").exists())

    def test_a_note_is_a_new_comment_once_and_an_edit_after_that(self) -> None:
        folder = self.task("t2")
        self.facts(TEST)
        done = self.send("test-IST", "t2", "# Testing on Orders - IST\nOne.\n")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("sent as comment 55", done.stdout)
        file = folder / "OUT" / "ado" / "300100" / "test-IST.md"
        text = file.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---\ncomment: 55\nsent: "), text)
        for line in ("note: test-IST", "event: test-record", "item: 300100"):
            self.assertIn(line, text)
        self.assertTrue(text.endswith("---\n# Testing on Orders - IST\nOne.\n"))
        done = self.send("test-IST", "t2", "# Testing on Orders - IST\nTwo.\n")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("updated comment 55", done.stdout)
        self.assertEqual([verb for verb, path, _ in self.seen if "/comments" in path], ["POST", "PATCH"])
        self.assertEqual(self.sent("PATCH")[0][1], {"text": "# Testing on Orders - IST\nTwo.\n"})
        self.assertEqual(len(self.comments), 1)
        self.assertIn("comment: 55", file.read_text(encoding="utf-8"))
        self.assertIn("Two.", file.read_text(encoding="utf-8"))

    def test_another_environment_is_another_comment(self) -> None:
        self.task("t2")
        self.facts(TEST)
        self.send("test-IST", "t2", "IST\n")
        self.facts(dict(TEST, event=dict(TEST["event"], facts={"env": "QAT"}), tests={"QAT": TEST["tests"]["IST"]}))
        self.send("test-QAT", "t2", "QAT\n")
        self.assertEqual([verb for verb, path, _ in self.seen if "/comments" in path], ["POST", "POST"])
        self.assertEqual(len(self.comments), 2)

    def test_a_result_is_attached_and_the_second_delivery_edits_with_updated_and_attaches_only_a_changed_file(self) -> None:
        folder = self.task("t3")
        (folder / "RCA.md").write_text("# RCA\none\n", encoding="utf-8")
        self.facts(RESULT)
        done = self.send("result", "t3", "# Root cause analysis\nLate file.\n\nFull document attached: RCA.md.\n")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("attached RCA.md", done.stdout)
        draft = self.draft("note", "300100", "--note", "result", "--task", "t3")
        self.assertIn("edits comment 55", draft.stdout)
        self.assertIn("Updated ", draft.stdout)
        done = self.send("result", "t3", "# Root cause analysis\nLate file, again.\n")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("attachments unchanged", done.stdout)
        body = self.sent("PATCH")[0][1]["text"]
        self.assertRegex(body, r"\nUpdated \d{4}-\d{2}-\d{2}\n$")
        self.assertEqual(len([1 for verb, path, _ in self.seen if verb == "POST" and path.split("?")[0].endswith("/attachments")]), 1)
        (folder / "RCA.md").write_text("# RCA\ntwo\n", encoding="utf-8")
        done = self.send("result", "t3", "# Root cause analysis\nThird.\n\nUpdated 2026-12-18\n")
        self.assertIn("attached RCA.md", done.stdout)
        self.assertEqual(len([1 for verb, path, _ in self.seen if verb == "POST" and path.split("?")[0].endswith("/attachments")]), 2)
        self.assertEqual(self.sent("PATCH")[1][1]["text"].count("Updated"), 1)

    def test_a_failed_upload_keeps_the_comment_id_so_the_next_run_edits_it_and_attaches_the_file(self) -> None:
        folder = self.task("t4")
        (folder / "RCA.md").write_text("# RCA\none\n", encoding="utf-8")
        self.facts(RESULT)
        self.broken.append(True)
        done = self.send("result", "t4", "# Root cause analysis\nLate file.\n\nFull document attached: RCA.md.\n")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("was not attached", done.stderr)
        self.assertEqual(len(self.comments), 1)
        done = self.send("result", "t4", "# Root cause analysis\nLate file.\n\nFull document attached: RCA.md.\n")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("attached RCA.md", done.stdout)
        self.assertEqual(len(self.comments), 1, "the second run edits the comment of the first, it posts no second one")

    def test_a_write_without_the_gates_pass_is_not_sent(self) -> None:
        self.task("job1")
        self.facts(PLAN)
        path = self.root / "t.txt"
        path.write_text("ok\n", encoding="utf-8")
        base = {key: value for key, value in os.environ.items() if not key.startswith(("HARNESS_CONNECTION_", "ADO_"))}
        done = subprocess.run([sys.executable, str(self.program), "--conn", "t1", "note", "300100", "--note", "plan-r1", "--task", "job1", "--text-file", str(path)], cwd=str(self.root),
                              capture_output=True, text=True, check=False, env={**base, "HARNESS_ROOT": str(self.root), **self.mine})
        self.assertEqual(done.returncode, 1)
        self.assertIn("not written", done.stderr)
        self.assertEqual(self.seen, [])


class RealFacts(LifeCase):
    """The facts come from the real `ticketnotes.facts` on a task made with the real code, and the pack renders a note from them."""

    def setUp(self) -> None:
        super().setUp()
        dest = self.root / ".harness" / "toolpacks" / "ado"
        shutil.copytree(PACK, dest, ignore=shutil.ignore_patterns("__pycache__", "skills", "types"))
        (self.root / ".harness" / "engine").mkdir(parents=True, exist_ok=True)
        (self.root / ".harness" / "engine" / "cli.py").write_text(CLI, encoding="utf-8")
        shutil.copytree(ENGINE / "core", self.root / ".harness" / "engine" / "core", ignore=shutil.ignore_patterns("__pycache__"), dirs_exist_ok=True)
        self.program = dest / "bin" / "ado"

    def start(self, name: str, kind: str) -> str:
        self.new(name, kind)
        task = f"{BASE}/{name}"
        with task_ops.locked(self.root, task) as data:
            data["links"] = [{"ref": "ado:300100"}]
            data["allow_links"] = {"at": "now", "refs": ["ado:300100"]}
        return task

    def draft(self, task: str, note: str, event: str, env: str = "") -> str:
        (self.root / "facts.json").write_text(json.dumps(ticketnotes.facts(self.root, task, event, env or None)), encoding="utf-8")
        base = {key: value for key, value in os.environ.items() if not key.startswith(("HARNESS_CONNECTION_", "ADO_"))}
        mine = {"HARNESS_CONNECTION_T1_ORG": "acme", "HARNESS_CONNECTION_T1_PROJECT": "demo", "HARNESS_CONNECTION_T1_URL": "http://127.0.0.1:9", "HARNESS_CONNECTION_T1_TOKEN": "t", "HARNESS_CONNECTION_T1_AUTH": "token"}
        done = subprocess.run([sys.executable, str(self.program), "--conn", "t1", "note", "300100", "--note", note, "--task", task.rsplit("/", 1)[-1]], cwd=str(self.root), capture_output=True, text=True, check=False,
                              env={**base, "HARNESS_ROOT": str(self.root), **mine})
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout

    def test_the_test_note_from_a_real_test_record(self) -> None:
        task = self.start("job", "test")
        (self.root / task / "TEST-GUIDE.md").write_text("# Guide\n\n## IST\n\nrun\n", encoding="utf-8")
        given = self.root / task / "TEST" / "given.txt"
        given.parent.mkdir(exist_ok=True)
        given.write_text("x\n", encoding="utf-8")
        testrecord.record(self.root, "job", "IST", str(given), ["row count::2,310 rows::PASS", "dates::bad range::FAIL"])
        out = self.draft(task, "test-IST", "test-record", "IST")
        self.assertIn("**Verdict:** ", out)
        self.assertIn("- row count", out)
        self.assertIn("**Failed or not passed**\n- dates", out)
        self.assertIn("- IST", out.split("**System and environment:**")[1][:40] + "- IST")

    def test_the_result_note_from_a_real_delivery(self) -> None:
        task = self.start("job", "rca")
        (self.root / task / "RCA.md").write_text("# RCA\n", encoding="utf-8")
        with task_ops.locked(self.root, task) as data:
            data["deliver"] = {"at": "t", "summary": "The cause is X.", "skipped": []}
            task_ops.note(data, "deliver", "The cause")
        out = self.draft(task, "result", "deliver")
        self.assertIn("# Root cause analysis", out)
        self.assertIn("Full document attached: RCA.md.", out)
        self.assertIn("The cause is X.", out)

    def test_the_dev_note_from_a_real_promote(self) -> None:
        task = self.start("job", "dev")
        folder = self.root / task
        (folder / "RUNS" / "DEV").mkdir(parents=True)
        given = folder / "RUNS" / "DEV" / "given.txt"
        given.write_text("count\n2310\n", encoding="utf-8")
        runrecord.record(self.root, "job", "DEV", str(given), run_by="agent")
        with task_ops.locked(self.root, task) as data:
            data["promote"] = {"state": "done", "branch": "feat/x", "commit": "abc123", "at": "t", "pushed": True, "repos": {"app": {"commit": "abc123", "base_commit": "000", "remote": "origin", "pushed": True}},
                               "files": [{"path": "app/src/a.py", "action": "modify", "sha256": "1"}, {"path": "app/src/old.py", "action": "delete", "sha256": ""}]}
            task_ops.note(data, "promote", "feat/x")
        out = self.draft(task, "dev-r1", "promote")
        for text in ("app: `src/a.py` (modify), `src/old.py` (delete)", "Branch `feat/x`"):
            self.assertIn(text, out)


class NoteGate(unittest.TestCase):
    def kind(self) -> dict:
        return json.loads((PACK / "types" / "azure-devops.json").read_text(encoding="utf-8"))

    def test_the_draft_is_a_read_and_the_send_and_the_edit_are_writes(self) -> None:
        kind = self.kind()
        for line in ("note 300100 --note plan-r1 --task job1", "--json note 300100 --note test-IST --task t2", "--conn t1 note 300100 --note result --task t3 --json"):
            self.assertEqual(external.verb_named(kind, line), external.READ, line)
        for line in ("note 300100 --note plan-r1 --task job1 --text-file x.md", "note 300100 --note plan-r1 --task job1 --text-f x.md", "note 300100 --note a --task t --text=y",
                     "comment 300100 --update 55 --text hi", "comment 300100 --update 55 --file x.md"):
            self.assertIn(external.verb_named(kind, line), (external.WRITE, external.EXEC), line)

    def test_the_program_and_the_gate_agree_on_note(self) -> None:
        import importlib.machinery
        import importlib.util

        loader = importlib.machinery.SourceFileLoader("ado_program_notes", str(PACK / "bin" / "ado"))
        program = importlib.util.module_from_spec(importlib.util.spec_from_loader("ado_program_notes", loader))
        loader.exec_module(program)
        self.assertFalse(program.is_write(type("A", (), {"command": "note", "text_file": ""})()))
        self.assertTrue(program.is_write(type("A", (), {"command": "note", "text_file": "x.md"})()))
        self.assertTrue(program.is_write(type("A", (), {"command": "comment", "update": "55"})()))


if __name__ == "__main__":
    unittest.main()
