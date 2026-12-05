"""Observe (B9-A, M5-2): one log file per session, who decided, what a refusal was about, stats and prune."""

from __future__ import annotations

import json
import os
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List

from support import HOOK, HarnessTestCase, payload, post_tool, pre_tool, subagent_start

GUARD = ".harness/policies/gate.json"
GREP = {"query": "sandbox", "isRegexp": False}
REVIEWER = {"name": "reviewer", "agent_type": "reviewer", "prompt": "检查评审包", "description": "check"}
EDIT = {"filePath": "/w/a.txt", "oldString": "a", "newString": "b"}


class ObserveCase(HarnessTestCase):
    def prompt(self, sid: str, text: str = "work") -> Dict[str, Any]:
        return self.hook(payload("UserPromptSubmit", sid, prompt=text))

    def path(self, relative: str) -> str:
        return str(self.root / relative)

    def last(self, sid: str) -> Dict[str, Any]:
        return self.session_log(sid)[-1]

    def policy_file(self) -> Path:
        return self.root / ".harness" / "policies" / "observe.json"

    def set_policy(self, **changes: Any) -> None:
        data = json.loads(self.policy_file().read_text(encoding="utf-8"))
        data.update(changes)
        self.policy_file().write_text(json.dumps(data), encoding="utf-8")

    def logs(self) -> Path:
        return self.root / ".harness" / "runtime" / "logs"

    def review_task(self, sid: str, n: int = 1) -> None:
        """A session that holds a task with `[review]=n`, a result, and one check open."""
        self.prompt(sid, f"[review]={n} 写 RCA")
        self.cli_json("task", "new", f"job-{sid}", "--kind", "rca", "--session-id", sid)
        (self.root / ".workspace" / "sandbox" / "tasks" / f"job-{sid}" / "RCA.md").write_text("v1\n", encoding="utf-8")
        self.cli_json("task", "review", "start", "--task", f"job-{sid}")


class SessionLogTests(ObserveCase):
    def test_every_session_has_its_own_file_and_there_is_no_shared_call_log(self) -> None:
        self.prompt("one")
        self.prompt("two")
        self.assertTrue((self.logs() / "vscode" / "one.jsonl").is_file())
        self.assertTrue((self.logs() / "vscode" / "two.jsonl").is_file())
        self.assertFalse((self.logs() / "hook-calls.jsonl").exists())
        self.assertEqual({row["session_id"] for row in self.session_log("one")}, {"one"})

    def test_a_line_has_the_event_the_modules_the_decision_and_the_time(self) -> None:
        self.prompt("fields")
        row = self.last("fields")
        for key in ("at", "surface", "engine", "event", "session_id", "modules", "decision", "ms", "pid"):
            self.assertIn(key, row)
        self.assertNotIn("level", row)
        self.assertEqual((row["event"], row["decision"]), ("UserPromptSubmit", "context"))
        self.assertIn("task", row["modules"])

    def test_an_allowed_call_leaves_no_paths_no_command_and_no_reason(self) -> None:
        self.hook(pre_tool("allowed", "read_file", {"filePath": self.path("secret/customer.sql")}))
        row = self.last("allowed")
        self.assertEqual(row["decision"], "none")
        self.assertEqual(row["tool_kind"], "read")
        for key in ("target", "reason", "judge", "by"):
            self.assertNotIn(key, row)
        self.assertNotIn("customer", json.dumps(row))

    def test_a_denied_call_names_the_module_the_paths_and_the_reason(self) -> None:
        self.hook(pre_tool("denied", "create_file", {"filePath": self.path(GUARD), "content": "x"}))
        row = self.last("denied")
        self.assertEqual((row["decision"], row["judge"], row["by"]), ("deny", "rule", ["gate"]))
        self.assertIn("guardrail", row["reason"])
        self.assertEqual(row["target"]["paths"], [self.path(GUARD)])

    def test_a_command_sent_to_a_person_is_recorded_as_a_human_judgement(self) -> None:
        self.hook(pre_tool("asked", "run_in_terminal", {"command": "rm build/old.txt"}))
        row = self.last("asked")
        self.assertEqual((row["decision"], row["judge"], row["by"]), ("ask", "human", ["gate"]))
        self.assertEqual(row["target"]["command"], "rm build/old.txt")

    def test_the_verdict_of_a_reviewer_call_is_recorded_with_the_reviewer_as_judge(self) -> None:
        self.review_task("verdict")
        self.hook(post_tool("verdict", "Agent", REVIEWER, "VERDICT: FAIL\n- RCA.md:1 missing"))
        row = self.last("verdict")
        self.assertEqual((row["judge"], row["verdict"], row["kind"]), ("reviewer", "FAIL", "task-review"))

    def test_a_repeated_denial_keeps_the_circuit_breaker_entry(self) -> None:
        for _ in range(3):
            self.hook(pre_tool("breaker", "create_file", {"filePath": self.path(GUARD), "content": "x"}))
        row = self.last("breaker")
        self.assertEqual(row["denial"]["count"], 3)
        self.assertTrue(row["denial"]["tripped"])
        self.assertEqual(row["by"], ["gate"])

    def test_the_model_and_transcript_of_a_session_start_are_kept(self) -> None:
        self.hook(payload("SessionStart", "start", source="new", model="claude-opus-5.5"))
        row = self.last("start")
        self.assertEqual(row["model"], "claude-opus-5.5")
        self.assertIn("transcript", row)

    def test_a_long_command_and_a_long_reason_are_cut_to_the_policy_size(self) -> None:
        self.set_policy(max_text_chars=40)
        self.hook(pre_tool("clip", "run_in_terminal", {"command": "rm " + "x " * 250}))
        row = self.last("clip")
        self.assertEqual(len(row["target"]["command"]), 41)
        self.assertTrue(row["target"]["command"].endswith("…"))
        self.assertLessEqual(len(row["reason"]), 41)

    def test_a_session_id_cannot_leave_the_log_folder(self) -> None:
        self.prompt("../../escape")
        files = [path.relative_to(self.logs()).as_posix() for path in self.logs().rglob("*.jsonl")]
        self.assertTrue(all(name.startswith("vscode/") and ".." not in name for name in files), files)
        self.assertFalse((self.root / "escape.jsonl").exists())

    def test_an_unreadable_input_goes_to_the_error_log_only(self) -> None:
        completed = self.run_script(HOOK, stdin="not json")
        self.assertEqual(completed.returncode, 0)
        self.assertEqual(list(self.logs().glob("*/*.jsonl")), [])
        self.assertTrue(self.log_lines("hook-errors.jsonl"))

    def test_a_subagent_session_records_its_parent(self) -> None:
        self.prompt("parent")
        self.hook(subagent_start("parent", "builder"))
        row = self.last("parent")
        self.assertEqual((row["event"], row["agent_type"]), ("SubagentStart", "builder"))


class SwitchTests(ObserveCase):
    def disable(self) -> None:
        path = self.root / ".harness" / "registry.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["modules"]["observe"]["enabled"] = False
        path.write_text(json.dumps(data), encoding="utf-8")

    def test_with_the_module_off_nothing_is_logged_and_the_hook_still_works(self) -> None:
        self.disable()
        output = self.hook(pre_tool("off", "create_file", {"filePath": self.path(GUARD), "content": "x"}))
        self.assertEqual(output["permissionDecision"], "deny")
        self.assertEqual(list(self.logs().glob("*/*.jsonl")), [])

    def test_a_broken_policy_falls_back_to_the_defaults_and_the_log_goes_on(self) -> None:
        self.policy_file().write_text("{broken", encoding="utf-8")
        self.prompt("broken-policy")
        self.assertEqual(len(self.session_log("broken-policy")), 1)

    def test_a_registry_without_observe_logs_nothing(self) -> None:
        path = self.root / ".harness" / "registry.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        del data["modules"]["observe"]
        path.write_text(json.dumps(data), encoding="utf-8")
        self.prompt("no-entry")
        self.assertEqual(list(self.logs().glob("*/*.jsonl")), [])


class CaptureTests(ObserveCase):
    def captures(self) -> List[Path]:
        return sorted((self.root / ".harness" / "runtime" / "capture").rglob("*.json"))

    def test_capture_is_off_by_default(self) -> None:
        self.prompt("cap-off")
        self.assertEqual(self.captures(), [])

    def test_capture_saves_the_raw_input_and_the_output_and_only_the_names_of_variables(self) -> None:
        self.set_policy(capture={"enabled": True})
        self.env["HARNESS_TEST_SECRET"] = "hunter2"
        self.prompt("cap-on", "hello")
        files = self.captures()
        self.assertEqual(len(files), 1)
        data = json.loads(files[0].read_text(encoding="utf-8"))
        self.assertEqual(data["argv_event"], "UserPromptSubmit")
        self.assertIn('"prompt": "hello"', data["stdin_raw"])
        self.assertEqual(data["stdin_json"]["prompt"], "hello")
        self.assertIn("HARNESS_TEST_SECRET", data["env_names"])
        self.assertNotIn("hunter2", json.dumps(data))
        self.assertIn("additionalContext", json.dumps(data["hook_output"]))


class StatsTests(ObserveCase):
    def stats(self, *arguments: str) -> Dict[str, Any]:
        return self.cli_json("stats", *arguments)

    def build(self) -> None:
        """Session a: two prompts, a read, a command a person must confirm. Session b: one prompt, a subagent and a guardrail write, both refused."""
        self.prompt("a", "work")
        self.prompt("a", "more")
        self.hook(pre_tool("a", "read_file", {"filePath": "/w/a.txt"}))
        self.hook(pre_tool("a", "run_in_terminal", {"command": "rm x"}))
        self.prompt("b")
        self.hook(pre_tool("b", "Agent", {"name": "x", "agent_type": "general-purpose", "prompt": "p"}))
        self.hook(pre_tool("b", "create_file", {"filePath": self.path(GUARD), "content": "x"}))

    def test_counts_prompts_tool_calls_refusals_and_asks(self) -> None:
        self.build()
        result = self.stats()
        self.assertEqual(result["sessions"], 2)
        self.assertEqual((result["prompts"], result["task_prompts"], result["tool_calls"]), (3, 0, 4))
        self.assertEqual(result["denied_by_module"], {"gate": 1, "task": 1})
        self.assertEqual(result["asked_by_module"], {"gate": 1})
        for gone in ("prompts_by_level", "tool_calls_by_level", "budget_denials", "verifier_verdicts"):
            self.assertNotIn(gone, result)
        self.assertNotIn("highest_level", result["recent_sessions"][0])

    def write_rows(self, rows: list) -> None:
        folder = self.logs() / "vscode"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "dup.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")

    def row(self, second: str, pid: int, tool: str = "read_file") -> Dict[str, Any]:
        return {"at": f"2026-10-03T10:00:{second}+00:00", "pid": pid, "event": "PreToolUse", "tool_name": tool, "tool_kind": "read",
                "decision": "allow", "from_subagent": False, "level": 1}

    def test_the_same_call_from_two_processes_at_once_is_a_possible_double_run(self) -> None:
        self.write_rows([self.row("01.000000", 11), self.row("01.050000", 12)])
        self.assertEqual(self.stats()["possible_double_runs"], 1)

    def test_other_pairs_are_not_double_runs(self) -> None:
        for rows in (
            [self.row("01.000000", 11), self.row("01.050000", 11)],                     # one process
            [self.row("01.000000", 11), self.row("01.050000", 12, "grep_search")],      # another tool
            [self.row("01.000000", 11), self.row("03.000000", 12)],                     # two seconds apart
        ):
            self.write_rows(rows)
            self.assertEqual(self.stats()["possible_double_runs"], 0)

    def test_hook_time_is_counted_per_event(self) -> None:
        self.build()
        result = self.stats()
        self.assertEqual(result["hook_time"]["calls"], result["calls"])
        self.assertGreater(result["hook_time"]["max_ms"], 0)
        self.assertEqual(result["hook_time_by_event"]["UserPromptSubmit"]["calls"], 3)

    def test_one_session_only(self) -> None:
        self.build()
        result = self.stats("--session-id", "b")
        self.assertEqual((result["sessions"], result["prompts"], result["tool_calls"]), (1, 1, 2))

    def test_review_verdicts_and_started_subagents(self) -> None:
        self.review_task("v", n=2)
        self.hook(post_tool("v", "Agent", REVIEWER, "VERDICT: PASS\n- ok"))
        self.cli_json("task", "review", "start")
        self.hook(post_tool("v", "Agent", REVIEWER, "VERDICT: FAIL\n- no"))
        self.hook(subagent_start("v", "reviewer"))
        result = self.stats()
        self.assertEqual(result["review_verdicts"], {"PASS": 1, "FAIL": 1})
        self.assertEqual(result["subagents_started"], {"reviewer": 1})

    def test_verdicts_logged_before_1_1_are_still_counted(self) -> None:
        folder = self.logs() / "vscode"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "old.jsonl").write_text(json.dumps({"at": "2026-10-01T00:00:00+00:00", "event": "PostToolUse", "judge": "verifier", "verdict": "PASS"}) + "\n", encoding="utf-8")
        self.assertEqual(self.stats()["review_verdicts"], {"PASS": 1})

    def test_days_keeps_only_recent_calls(self) -> None:
        self.build()
        path = self.logs() / "vscode" / "a.jsonl"
        old = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat()
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        for row in rows:
            row["at"] = old
        path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
        result = self.stats("--days", "5")
        self.assertEqual(result["sessions"], 1)
        self.assertEqual(self.stats("--days", "30")["sessions"], 2)

    def test_hook_errors_follow_the_days_window(self) -> None:
        self.run_script(HOOK, stdin="not json")
        self.assertEqual(self.stats()["hook_errors"], 1)
        path = self.logs() / "hook-errors.jsonl"
        row = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
        row["at"] = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat()
        path.write_text(json.dumps(row) + "\n", encoding="utf-8")
        self.assertEqual(self.stats("--days", "5")["hook_errors"], 0)
        self.assertEqual(self.stats("--days", "30")["hook_errors"], 1)

    def test_no_logs_gives_zeros(self) -> None:
        result = self.stats()
        self.assertEqual((result["sessions"], result["calls"], result["hook_time"]["calls"]), (0, 0, 0))

    def test_a_half_written_last_line_is_skipped(self) -> None:
        self.prompt("half")
        with (self.logs() / "vscode" / "half.jsonl").open("a", encoding="utf-8") as handle:
            handle.write('{"event": "Stop", "ms":')
        self.assertEqual(self.stats()["calls"], 1)


class PruneTests(ObserveCase):
    def age(self, session: str, days: float) -> None:
        stamp = time.time() - days * 86400
        os.utime(self.logs() / "vscode" / f"{session}.jsonl", (stamp, stamp))

    def test_deletes_only_logs_older_than_the_days_and_nothing_else(self) -> None:
        self.prompt("old")
        self.prompt("new")
        self.age("old", 40)
        result = self.cli_json("logs", "prune", "--days", "30")
        self.assertEqual(result["deleted"], ["vscode/old.jsonl"])
        self.assertEqual(result["kept"], 1)
        self.assertFalse((self.logs() / "vscode" / "old.jsonl").exists())
        self.assertTrue((self.logs() / "vscode" / "new.jsonl").exists())
        self.assertTrue((self.root / ".harness" / "runtime" / "state" / "vscode" / "old.json").exists())

    def test_dry_run_deletes_nothing(self) -> None:
        self.prompt("old")
        self.age("old", 40)
        result = self.cli_json("logs", "prune", "--days", "30", "--dry-run")
        self.assertEqual(result["would_delete"], ["vscode/old.jsonl"])
        self.assertTrue((self.logs() / "vscode" / "old.jsonl").exists())

    def test_the_error_log_is_never_pruned(self) -> None:
        self.run_script(HOOK, stdin="not json")
        stamp = time.time() - 90 * 86400
        os.utime(self.logs() / "hook-errors.jsonl", (stamp, stamp))
        self.cli_json("logs", "prune", "--days", "1")
        self.assertTrue((self.logs() / "hook-errors.jsonl").exists())

    def test_days_must_be_one_or_more(self) -> None:
        completed = self.cli("logs", "prune", "--days", "0")
        self.assertEqual(completed.returncode, 1)
        self.assertIn("--days", completed.stderr)

    def test_an_agent_running_prune_is_refused(self) -> None:
        """1.9.4 (the decided gate lists, B5): the logs are the gate's record, so the agent never deletes them; the person runs `logs prune` or deletes in the settings. It was a hold before."""
        self.assertEqual(self.hook(pre_tool("agent", "run_in_terminal", {"command": "harness logs prune --days 1"}))["permissionDecision"], "deny")  # the short command too
        output = self.hook(pre_tool("agent", "run_in_terminal", {"command": "python3 .harness/engine/cli.py logs prune --days 1"}))
        self.assertEqual(output["permissionDecision"], "deny")


if __name__ == "__main__":
    unittest.main()


class RedactTests(unittest.TestCase):
    """M43-3: the log keeps the command of a refused call; the values of passwords and tokens in it become ***."""

    def test_the_path_of_a_draft_with_its_code_is_not_a_key(self) -> None:
        """1.7.21: `OUTBOX/435E00-ado.md` under a long task path was shown as `.***.md` in the agent's reply."""
        from core import redact

        line = "draft: .workspace/sandbox/tasks/t3-read/OUTBOX/435E00-ado.md"
        self.assertEqual(redact.text(line), line)
        self.assertIn("***", redact.text("key AbCdEfGhIjKlMnOpQrStUvWxYz0123456789AbCdEf/aB3dE5gH7jK9mN1pQ3sT5uW7yZ9aB1cD3eF5gH7iJ9kL1mN3oP5qR7sT9uV"))

    def test_a_hex_digest_stays_but_a_named_one_is_masked(self) -> None:
        """1.8.31: a certificate thumbprint (40 hex) in `certutil -store -v My <thumbprint>` was shown as `***` on the board."""
        from core import redact

        sha1, sha256 = "5f04eccba3d7b440d959b1d476db3be73770dfba", "A" * 32 + "0123456789abcdef" * 2
        for text in ("certutil -store -v My " + sha1, "commit " + sha1.upper() + " fixed", "sha256 " + sha256):
            with self.subTest(text):
                self.assertEqual(redact.text(text), text)
        self.assertEqual(redact.text("token=" + sha1), "token=***")
        self.assertIn("***", redact.text("key " + sha1 + "ab"))  # 42 characters: not a digest length

    def test_common_spellings_of_a_secret_are_masked(self) -> None:
        from core import redact

        cases = {
            'sqlcmd -S dev -U sa -P "S3cr3t!" -Q "SELECT 1"': 'sqlcmd -S dev -U sa -P *** -Q "SELECT 1"',
            "SQLCMDPASSWORD=S3cr3t sqlcmd -S dev": "SQLCMDPASSWORD=*** sqlcmd -S dev",
            "AZURE_DEVOPS_EXT_PAT=abc123 tool query": "AZURE_DEVOPS_EXT_PAT=*** tool query",
            "tool login --password hunter2 --username me": "tool login --password *** --username me",
            "tool --client-secret=xyz --token abc": "tool --client-secret=*** --token ***",
            'cmd "Server=x;User Id=sa;Password=pw123;Database=d"': 'cmd "Server=x;User Id=sa;Password=***;Database=d"',
            "curl -H 'Authorization: Bearer eyJabc.def' https://u:pw@host/x": "curl -H 'Authorization: Bearer ***' https://u:***@host/x",
            'echo {"token": "t0k3n", "name": "n"}': 'echo {"token": "***", "name": "n"}',
        }
        for text, expected in cases.items():
            with self.subTest(text):
                self.assertEqual(redact.text(text), expected)

    def test_what_only_looks_like_a_secret_stays(self) -> None:
        from core import redact

        for text in ("MY_PATH=/opt/x tool --path /tmp/a --port 5 -Port 6", "pwd && ls", "git log -p", "tool --patch x.diff", ""):
            with self.subTest(text):
                self.assertEqual(redact.text(text), text)
        self.assertEqual(redact.text(None), "")

