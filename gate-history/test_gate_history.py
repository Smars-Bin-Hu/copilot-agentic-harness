"""Tests of gate-history.py: python3 -m unittest -q test_gate_history (in this folder). Made-up log lines only."""

import importlib.util
import io
import json
import os
import shutil
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("gate_history", str(HERE / "gate-history.py"))
gh = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gh)  # type: ignore[union-attr]

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)


def held(command="", at=None, kind=None, decision="deny", session="s-1", reason="Refused: no. More text.", external=None, tool="Bash", paths=None):
    row = {"event": "PreToolUse", "decision": decision, "session_id": session, "at": (at or NOW - timedelta(hours=1)).isoformat(),
           "reason": reason, "tool_name": tool, "tool_kind": "terminal" if command else "edit", "judge": "human" if decision == "ask" else "rule",
           "target": {"command": command, "paths": paths or []}}
    if kind:
        row["kind"] = kind
    if external:
        row["external"] = external
    return row


class Harness:
    """A harness folder in a temp dir with hook logs and task.json files."""

    def __init__(self):
        self.root = Path(tempfile.mkdtemp())
        (self.root / ".harness" / "runtime" / "logs" / "vscode").mkdir(parents=True)

    def log(self, name, rows, surface="vscode", mtime=None):
        folder = self.root / ".harness" / "runtime" / "logs" / surface
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / name
        with open(path, "w", encoding="utf-8") as f:
            for row in rows:
                f.write((row if isinstance(row, str) else json.dumps(row)) + "\n")
        if mtime is not None:
            os.utime(path, (mtime, mtime))
        return path

    def task(self, name, sessions, nested=True, taken=None):
        folder = self.root / ".workspace" / "sandbox" / "tasks" / name / (".task" if nested else "")
        folder.mkdir(parents=True, exist_ok=True)
        at = (taken or NOW - timedelta(days=30)).isoformat()
        data = {"task": ".workspace/sandbox/tasks/" + name, "name": name, "session_id": sessions[0], "created_at": at,
                "sessions": [{"session_id": s, "at": at} for s in sessions]}
        (folder / "task.json").write_text(json.dumps(data), encoding="utf-8")

    def run(self, number=None, days=7, top=15):
        return gh.run(self.root, number, days, top, now=NOW)

    def close(self):
        shutil.rmtree(self.root, ignore_errors=True)


class ShapeTests(unittest.TestCase):
    def test_cd_and_assignments_dropped(self):
        self.assertEqual(gh.shape('cd /repo; X=1; $e = Get-Date; $env:P="a b"; git status'), "git status")
        self.assertEqual(gh.shape("cd C:\\work && export A=1 && npm install --save left-pad"), "npm install --save …")

    def test_values_replaced(self):
        self.assertEqual(gh.shape('sqlcmd -S localhost,14333 -d walkdb -Q "SELECT 1; SELECT 2" -o /tmp/r.txt 2>&1'), "sqlcmd -S … -d … -Q … -o … 2>&1")
        self.assertEqual(gh.shape("curl -sI http://127.0.0.1:8891/ | head -1"), "curl -sI …")
        self.assertEqual(gh.shape("az rest --method patch --uri=https://x/y?a=1 --body @OUTBOX/s.json"), "az rest --method … --uri=… --body …")
        self.assertEqual(gh.shape('sqlcmd -Q "x" -W -s"|"'), "sqlcmd -Q … -W -s …")
        self.assertEqual(gh.shape("cat a.txt b c 42"), "cat …")

    def test_two_spellings_same_shape(self):
        one = gh.shape("cd /a; sqlcmd -S srv1 -Q 'SELECT * FROM orders'")
        two = gh.shape('$q = "x";  sqlcmd   -S "srv 2"   -Q "UPDATE t\nSET a = 1"')
        three = gh.shape('& "C:\\Tools\\SQLCMD.EXE" -S srv3 -Q "select 1"')
        self.assertEqual(one, two)
        self.assertEqual(one, three)

    def test_different_subcommand_different_shape(self):
        self.assertNotEqual(gh.shape("git push origin main"), gh.shape("git reset --hard HEAD~1"))
        self.assertNotEqual(gh.shape("az boards work-item update --id 1"), gh.shape("az boards work-item show --id 1"))

    def test_external_keeps_the_system_segment(self):
        cmd = 'echo start; harness as db-dev -- sqlcmd -S h,1 -Q "UPDATE t SET a=1" | Select-Object -First 3'
        self.assertEqual(gh.shape(cmd, {"system": "db-dev", "target": "t"}), "harness as … -- sqlcmd -S … -Q …")
        self.assertEqual(gh.shape(cmd), "echo …")  # not an outside call: the first segment
        self.assertEqual(gh.shape("echo x; sqlcmd -Q y", {"target": "sqlcmd"}), "sqlcmd -Q …")

    def test_quoted_separators_do_not_split(self):
        self.assertEqual(gh.shape('psql -c "a; b && c | d"'), "psql -c …")

    def test_empty_and_only_cd(self):
        self.assertEqual(gh.shape(""), "…")
        self.assertEqual(gh.shape("cd /x"), "…")

    def test_file_tool_shape(self):
        self.assertEqual(gh.call_shape(held(tool="edit_file", paths=["/a/b.json"])), "edit_file …")


class LabelTests(unittest.TestCase):
    def test_every_kind_has_a_label(self):
        for kind, label in gh.KIND_LABELS.items():
            self.assertEqual(gh.label_of({"kind": kind}), label)
            self.assertTrue(label)

    def test_labels_named_in_the_goal(self):
        self.assertEqual(gh.label_of({"kind": "external-outbox"}), "写·等批准")
        self.assertEqual(gh.label_of({"kind": "external-unknown"}), "认不出")
        self.assertEqual(gh.label_of({"kind": "secret"}), "秘密文件")
        self.assertEqual(gh.label_of({"kind": "external-blocked"}), "拒绝")
        self.assertEqual(gh.label_of({"kind": "git-approval"}), "git")
        self.assertEqual(gh.label_of({"kind": "script-guardrail"}), "守护文件")

    def test_no_kind_by_reason(self):
        self.assertEqual(gh.label_of({"decision": "ask", "reason": "The user must confirm this terminal command: it goes on the network."}), "网络")
        self.assertEqual(gh.label_of({"decision": "ask", "reason": "用户要确认这条终端命令：会访问网络。"}), "网络")
        self.assertEqual(gh.label_of({"decision": "deny", "reason": "Refused: it writes one guardrail file."}), "守护文件")
        self.assertEqual(gh.label_of({"decision": "ask", "reason": "...: it rewrites or drops git history"}), "git")
        self.assertEqual(gh.label_of({"decision": "ask", "reason": "...: it deletes files."}), "删除")
        self.assertEqual(gh.label_of({"decision": "ask", "reason": "...: it installs packages."}), "安装")
        self.assertEqual(gh.label_of({"decision": "ask", "reason": "", "external": {"system": "pack"}}), "外部·等确认")
        self.assertEqual(gh.label_of({"decision": "ask", "reason": "something"}), "等确认")
        self.assertEqual(gh.label_of({"decision": "deny", "reason": "This terminal command is refused: it runs with administrator rights."}), "拒绝")

    def test_unknown_kind_shown_raw(self):
        self.assertEqual(gh.label_of({"kind": "brand-new-kind"}), "brand-new-kind")


class ReadTests(unittest.TestCase):
    def setUp(self):
        self.h = Harness()

    def tearDown(self):
        self.h.close()

    def test_only_held_pretooluse_counted_and_bad_lines(self):
        self.h.log("s-1.jsonl", [
            held("curl -s http://a", decision="ask", reason="The user must confirm this terminal command: it goes on the network."),
            {"event": "PreToolUse", "decision": "allow", "at": NOW.isoformat(), "target": {"command": "ls"}},
            {"event": "PostToolUse", "decision": "deny", "at": NOW.isoformat()},
            '{"event": "PreToolUse", "decision": "deny", "at": "2026-12-0',  # cut off
            '["deny"]',
            json.dumps(dict(held("x"), at="not a time")),
            "",
        ])
        self.h.log("hook-errors.jsonl", [held("rm -rf /")])
        rows, bad = gh.read_held(self.h.root, NOW - timedelta(days=7))
        self.assertEqual([r["target"]["command"] for r in rows], ["curl -s http://a"])
        self.assertEqual(bad, 3)
        out = self.h.run()
        self.assertIn("跳过 3 行坏记录", out[-1])

    def test_window_cut(self):
        self.h.log("new.jsonl", [held("git push a", kind="git-approval", at=NOW - timedelta(days=2)),
                                 held("git push b", kind="git-approval", at=NOW - timedelta(days=9))])
        old = self.h.log("old.jsonl", [held("git push c", kind="git-approval", at=NOW - timedelta(days=1))], mtime=(NOW - timedelta(days=10)).timestamp())
        rows, _ = gh.read_held(self.h.root, NOW - timedelta(days=7))
        self.assertEqual([r["target"]["command"] for r in rows], ["git push a"])  # b is before the window; old.jsonl was not opened (mtime)
        rows, _ = gh.read_held(self.h.root, NOW - timedelta(days=30))
        self.assertEqual(len(rows), 3)
        self.assertTrue(old.exists())

    def test_task_mapping(self):
        self.h.task("orders-rca", ["sess-aaaa-1", "sess-aaaa-2"])
        self.h.task("flat-task", ["sess-bbbb"], nested=False)
        names = gh.task_names(self.h.root)
        self.assertEqual(sorted(names), ["sess-aaaa-1", "sess-aaaa-2", "sess-bbbb"])
        self.assertEqual(gh.task_of({"session_id": "sess-aaaa-2", "_at": NOW}, names), "orders-rca")
        self.assertEqual(gh.task_of({"session_id": "sess-bbbb", "_at": NOW}, names), "flat-task")
        self.assertEqual(gh.task_of({"session_id": "0c54ceb5-3f53-479b"}, names), "0c54ceb5")
        self.assertEqual(gh.task_of({"session_id": "zzz", "task": "from-log"}, names), "from-log")

    def test_one_session_two_tasks(self):
        self.h.task("first", ["shared"], taken=NOW - timedelta(hours=3))
        self.h.task("second", ["shared"], taken=NOW - timedelta(hours=1))
        names = gh.task_names(self.h.root)
        self.assertEqual(gh.task_of({"session_id": "shared", "_at": NOW - timedelta(hours=2)}, names), "first")
        self.assertEqual(gh.task_of({"session_id": "shared", "_at": NOW - timedelta(minutes=5)}, names), "second")
        self.assertEqual(gh.task_of({"session_id": "shared", "_at": NOW - timedelta(hours=9)}, names), "first")  # before both: the first


class OutputTests(unittest.TestCase):
    def setUp(self):
        self.h = Harness()
        rows = []
        for i in range(20):  # 20 kinds: kind i appears i+1 times (programs p0..p19)
            for j in range(i + 1):
                rows.append(held(f"cd /x; p{i} run --n {j}", kind="external-outbox", at=NOW - timedelta(hours=i + 1, minutes=j),
                                 external={"system": "s", "target": ""}, session="sess-%d" % (j % 2)))
        rows.append(held("weird thing", kind="brand-new-kind"))
        self.h.log("a.jsonl", rows[: len(rows) // 2])
        self.h.log("b.jsonl", rows[len(rows) // 2:])
        self.h.task("task-zero", ["sess-0"])

    def tearDown(self):
        self.h.close()

    def test_screen_fits_and_top_cut(self):
        out = self.h.run()
        self.assertLessEqual(len(out), 25)
        for line in out:
            self.assertLessEqual(gh.width(line), 100, line)
        self.assertEqual(len([l for l in out if l.startswith("#")]), 15)
        self.assertIn("211 次，21 种", out[0])
        self.assertTrue(out[1].startswith("#1 ") and "p19 run --n …" in out[1] and " 20  写·等批准" in out[1])
        self.assertIn("还有 6 种没列出", out[-1])
        self.assertEqual(len([l for l in self.h.run(top=3) if l.startswith("#")]), 3)

    def test_unknown_kind_listed(self):
        out = self.h.run(top=50)
        self.assertTrue(any("brand-new-kind" in l and "weird thing" in l for l in out))

    def test_stable_numbers(self):
        first = self.h.run()
        # the same data written in another file order gives the same numbers
        h2 = Harness()
        try:
            rows = [json.loads(l) for p in sorted((self.h.root / ".harness/runtime/logs/vscode").iterdir()) for l in p.read_text(encoding="utf-8").splitlines()]
            h2.log("z.jsonl", list(reversed(rows)))
            self.assertEqual(h2.run(), first)
        finally:
            h2.close()
        # equal counts: the newer last time first, then the shape
        h3 = Harness()
        try:
            h3.log("c.jsonl", [held("b1 x", kind="secret", at=NOW - timedelta(hours=2)), held("a1 x", kind="secret", at=NOW - timedelta(hours=2)),
                               held("c1 x", kind="secret", at=NOW - timedelta(hours=1))])
            lines = [l for l in h3.run() if l.startswith("#")]
            self.assertEqual([l.split()[1] for l in lines], ["c1", "a1", "b1"])
        finally:
            h3.close()

    def test_one_group_view(self):
        out = self.h.run(number=2)  # p18: 19 calls, 19 different commands
        text = "\n".join(out)
        self.assertTrue(out[0].startswith("#2  p18 run --n …"))
        self.assertIn("原因：写·等批准    19 次", text)
        self.assertIn("原话：Refused: no.", text)
        self.assertNotIn("More text", text)
        self.assertIn("task-zero ×10", text)
        self.assertIn("sess-1 ×9", text)
        commands = [l for l in out if l.startswith("- ")]
        self.assertEqual(len(commands), 5)
        self.assertIn("p18 run --n 0", commands[0])  # newest first (j=0 is the newest)
        self.assertIn("另有 14 条不同的没列出", text)
        self.assertIn("没有 #99", self.h.run(number=99)[0])

    def test_one_group_same_command_counted_and_cut(self):
        h = Harness()
        try:
            long_sql = "SELECT " + "x, " * 200 + "1"
            h.log("s.jsonl", [held(f'sqlcmd -Q "{long_sql}"', kind="secret", at=NOW - timedelta(minutes=m)) for m in (1, 2)])
            out = h.run(number=1)
            line = [l for l in out if l.startswith("- ")]
            self.assertEqual(len(line), 1)
            self.assertTrue(line[0].endswith("...（×2）"))
            self.assertLessEqual(len(line[0]), 330)
        finally:
            h.close()

    def test_empty(self):
        h = Harness()
        try:
            out = h.run()
            self.assertIn("0 次，0 种", out[0])
            self.assertIn("没有", out[1])
        finally:
            h.close()


class MainTests(unittest.TestCase):
    def test_args(self):
        self.assertEqual(gh.parse_args(["D:\\h", "3", "--days", "2"])[0], {"folder": "D:\\h", "number": 3, "days": 2, "top": 15, "help": False})
        self.assertEqual(gh.parse_args(["#4"])[0]["number"], 4)
        self.assertIsNone(gh.parse_args(["--days", "x"])[0])

    def test_not_a_harness_folder(self):
        folder = tempfile.mkdtemp()
        try:
            err = io.StringIO()
            import contextlib
            with contextlib.redirect_stderr(err):
                self.assertEqual(gh.main([folder]), 2)
            self.assertIn("不是 harness 文件夹", err.getvalue())
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def test_main_prints(self):
        h = Harness()
        try:
            h.log("s.jsonl", [held("git push --force x y", kind="git-approval", at=datetime.now(timezone.utc) - timedelta(minutes=5))])
            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(gh.main([str(h.root)]), 0)
            self.assertIn("git push --force …", buf.getvalue())
        finally:
            h.close()


if __name__ == "__main__":
    unittest.main()
