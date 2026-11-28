"""cli.py doctor, and repository layout rules that doctor does not cover."""

from __future__ import annotations

import ast
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from support import CLI, ENGINE, REPO


def copy_repo(destination: Path) -> None:
    """The parts of the repository that doctor looks at."""
    ignore = shutil.ignore_patterns("__pycache__", "runtime", "*.pyc", "*.override.json")
    shutil.copytree(REPO / ".github", destination / ".github", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))  # the skills' own template *.override.json files stay
    shutil.copytree(REPO / ".harness", destination / ".harness", ignore=ignore)
    for name in ("Start Harness.command", "Start Harness.cmd"):
        shutil.copy2(REPO / name, destination / name)
    shutil.copytree(REPO / "docs", destination / "docs")  # skills link to it, and doctor checks those links
    (destination / ".workspace").mkdir()
    shutil.copy(REPO / ".workspace" / "README.md", destination / ".workspace" / "README.md")  # a module lists it


# The release data the banner prints: read it, so a version bump does not break the tests.
REGISTRY = json.loads((REPO / ".harness" / "registry.json").read_text(encoding="utf-8"))
VERSION = REGISTRY["version"]

# The Level entry skills are an exception to the prefix rule (skills.instructions.md).
LEVEL_ENTRY_SKILLS = ("l1", "l2", "l3")

class DoctorTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self.root = Path(self._temporary.name)
        copy_repo(self.root)
        # Isolate the git user.name lookup from whatever is (or is not) set on the machine
        # running the tests: without this, test_instructions_with_a_broad_apply_to_are_loaded
        # flips on a machine that has no global git user.name configured.
        self._git_global_config = self.root / "git-global-config"
        self._git_global_config.write_text("[user]\n\tname = Test User\n", encoding="utf-8")

    def env(self, **extra: str) -> dict:
        """The environment of a machine that is set up: the launcher of this copy is in PATH."""
        path = str(self.root / ".harness" / "bin") + os.pathsep + os.environ.get("PATH", "")
        return {
            **os.environ,
            "HARNESS_ROOT": str(self.root),
            "PATH": path,
            "GIT_CONFIG_GLOBAL": str(self._git_global_config),
            "GIT_CONFIG_NOSYSTEM": "1",
            **extra,
        }

    def doctor(self, **extra: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(CLI), "doctor"],
            text=True,
            encoding="utf-8",
            capture_output=True,
            env=self.env(**extra),
            check=False,
        )

    def doctor_as(self, encoding: str) -> bytes:
        """doctor with stdout in `encoding`, as a Windows pipe has it. The bytes, not decoded."""
        return subprocess.run(
            [sys.executable, str(CLI), "doctor"],
            capture_output=True,
            env=self.env(PYTHONIOENCODING=encoding),
            check=False,
        ).stdout

    def test_it_says_how_chinese_is_printed_here(self) -> None:
        """ISSUE-20261005-03: a Windows pipe is cp1252 and cannot write Chinese. `auto` prints UTF-8 there and doctor says so."""
        fine = self.doctor(PYTHONIOENCODING="utf-8").stdout  # a pipe that can write Chinese, whatever this machine gives a pipe
        self.assertIn("输出编码：stdout=utf-8", fine)
        self.assertIn("output.encoding=auto", fine)
        self.assertIn("中文样例：成果已写入（这一行能读，中文输出就正常）", fine)
        self.assertNotIn("原来是", fine)
        self.assertNotIn("UTF-8 样例", fine)
        narrow = self.doctor_as("cp1252").decode("utf-8")  # UTF-8 bytes on the cp1252 pipe
        self.assertIn("[OK]    输出编码：stdout=utf-8", narrow)
        self.assertIn("output.encoding=auto（这里原来是 cp1252，写不出中文，auto 改用了 UTF-8）", narrow)
        self.assertIn('是乱码，就在 .harness/policies/cli.override.json 写 {"output": {"encoding": "native"}}', narrow)
        self.assertNotIn("\\u", narrow)
        self.assertNotIn("[WARN]  输出编码", narrow)
        self.assertNotIn("[INFO]", narrow)
        self.assertTrue(narrow.rstrip().endswith('{"errors": 0}'))

    def test_auto_prints_utf8_on_a_pipe_that_cannot_write_chinese_on_both_streams(self) -> None:
        refused = subprocess.run(
            [sys.executable, str(CLI), "task", "status"], capture_output=True, check=False,
            env=self.env(PYTHONIOENCODING="cp1252"),
        )
        self.assertIn("没有进行中的任务", refused.stderr.decode("utf-8"))
        self.assertNotIn(b"\\u", refused.stderr)

    def test_native_keeps_the_encoding_of_the_pipe_and_doctor_shows_what_utf8_looks_like(self) -> None:
        (self.root / ".harness" / "policies" / "cli.override.json").write_text('{"output": {"encoding": "native"}}', encoding="utf-8")
        narrow = self.doctor_as("cp1252")
        self.assertIn(b"[WARN]  \\u8f93\\u51fa\\u7f16\\u7801", narrow)  # 输出编码, escaped: what the company machine showed
        self.assertIn(b"stdout=cp1252", narrow)
        self.assertIn(b"output.encoding=native", narrow)
        sample = [line for line in narrow.splitlines() if line.startswith(b"[INFO]")]
        self.assertEqual(len(sample), 1)
        self.assertIn("UTF-8 样例：中文样例：成果已写入", sample[0].decode("utf-8"))  # raw UTF-8 bytes, whatever the stream is
        self.assertIn("cli.override.json", sample[0].decode("utf-8"))
        self.assertIn("改成 auto 或 utf-8", sample[0].decode("utf-8"))
        self.assertTrue(narrow.rstrip().endswith(b'{"errors": 0}'))
        self.assertIn("输出编码：stdout=utf-8", self.doctor(PYTHONIOENCODING="utf-8").stdout)  # a pipe that can write Chinese is left as it is

    def test_the_switch_prints_utf8_whatever_the_terminal_says(self) -> None:
        (self.root / ".harness" / "policies" / "cli.override.json").write_text('{"output": {"encoding": "utf-8"}}', encoding="utf-8")
        text = self.doctor_as("cp1252").decode("utf-8")
        self.assertIn("输出编码：stdout=utf-8", text)
        self.assertIn("output.encoding=utf-8", text)
        self.assertNotIn("\\u", text)
        refused = subprocess.run(
            [sys.executable, str(CLI), "task", "status"], capture_output=True, check=False,
            env=self.env(PYTHONIOENCODING="cp1252"),
        )
        self.assertIn("没有进行中的任务", refused.stderr.decode("utf-8"))  # stderr follows the switch too

    def test_a_wrong_or_broken_output_setting_is_reported_and_printing_goes_on(self) -> None:
        override = self.root / ".harness" / "policies" / "cli.override.json"
        override.write_text('{"output": {"encoding": "gbk"}}', encoding="utf-8")
        result = self.doctor()
        self.assertEqual(result.returncode, 1)
        self.assertIn("output.encoding 是 `gbk`", result.stdout)
        self.assertIn("output.encoding=auto", result.stdout)
        override.write_text("{not json", encoding="utf-8")
        result = self.doctor()
        self.assertIn("[ERROR]", result.stdout)
        self.assertEqual(self.version().stdout.strip(), f"harness {VERSION}")  # the CLI still prints

    def edit_json(self, relative: str, change) -> None:
        path = self.root / relative
        data = json.loads(path.read_text(encoding="utf-8"))
        change(data)
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def test_a_clean_copy_passes(self) -> None:
        result = self.doctor()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertNotIn("[ERROR]", result.stdout)

    def test_a_missing_optional_package_is_a_warning_with_the_command_and_never_an_error(self) -> None:
        policy = self.root / ".harness" / "policies" / "tools.override.json"
        policy.write_text(json.dumps({"python": {"install_command": f"{sys.executable} -m pip install {{package}}"},
                                      "optional_packages": [{"module": "no_such_a", "package": "pkg-a", "used_for": "x"}, {"module": "json", "package": "json-not-needed", "used_for": "y"}]}), encoding="utf-8")
        result = self.doctor(HARNESS_LANGUAGE="en")
        self.assertEqual(result.returncode, 0, result.stdout)
        line = next(item for item in result.stdout.splitlines() if "not installed" in item)
        self.assertTrue(line.startswith("[WARN]"), line)
        self.assertIn("pkg-a", line)
        self.assertNotIn("json-not-needed", line)
        self.assertIn(f"{sys.executable} -m pip install pkg-a", line)

    def test_a_missing_optional_package_without_an_install_command_points_at_setup(self) -> None:
        policy = self.root / ".harness" / "policies" / "tools.override.json"
        policy.write_text(json.dumps({"optional_packages": [{"module": "no_such_a", "package": "pkg-a", "used_for": "x"}]}), encoding="utf-8")
        line = next(item for item in self.doctor(HARNESS_LANGUAGE="en").stdout.splitlines() if "not installed" in item)
        self.assertIn("task intake setup", line)
        self.assertNotIn("pip install", line)

    def test_installed_optional_packages_are_an_ok_line(self) -> None:
        policy = self.root / ".harness" / "policies" / "tools.override.json"
        policy.write_text(json.dumps({"optional_packages": [{"module": "json", "package": "json-pkg", "used_for": "x"}]}), encoding="utf-8")
        result = self.doctor(HARNESS_LANGUAGE="en")
        self.assertIn("[OK]    Optional readers are installed: json-pkg", result.stdout)

    def version(self, *flags: str) -> subprocess.CompletedProcess:
        """`--version --short`: one line, for scripts. Pass `flags=("--version",)` for the banner."""
        return subprocess.run(
            [sys.executable, str(CLI), *(flags or ("--version", "--short"))],
            text=True,
            encoding="utf-8",
            capture_output=True,
            env=self.env(),
            check=False,
        )

    def test_version_prints_the_registry_version(self) -> None:
        result = self.version()
        self.assertEqual((result.returncode, result.stdout.strip()), (0, f"harness {VERSION}"), result.stderr)

    def test_user_gives_the_name_from_the_override_and_else_from_git(self) -> None:
        """M9-2: the name an agent writes where a file needs an author."""
        def who() -> dict:
            done = subprocess.run([sys.executable, str(CLI), "user"], text=True, encoding="utf-8", capture_output=True, env=self.env(), check=False)
            self.assertEqual(done.returncode, 0, done.stderr)
            return json.loads(done.stdout)

        self.assertIn(who()["source"], ("git", "none"))  # the copy is no git repository: whatever git says for this machine
        override = self.root / ".harness" / "policies" / "user.override.json"
        override.write_text('{"name": "  胡斌  "}', encoding="utf-8")
        self.assertEqual(who(), {"name": "胡斌", "source": "user.override.json", "skill_prefix": ""})
        override.write_text('{"name": "胡斌", "skill_prefix": "acme"}', encoding="utf-8")
        self.assertEqual(who()["skill_prefix"], "acme")
        override.write_text('{"name": "  胡斌  "}', encoding="utf-8")
        self.assertIn("用户名字：胡斌（来自 user.override.json）", self.doctor().stdout)
        override.write_text('{"name": 7}', encoding="utf-8")
        result = self.doctor()
        self.assertEqual(result.returncode, 1)
        self.assertIn("user.json 的 name 要是一段文字", result.stdout)

    def test_version_shows_the_banner_with_the_release_date_and_the_authors(self) -> None:
        """M9-1. Drawn letters on UTF-8, as this pipe is; the ASCII letters are in test_setup.BannerTests."""
        result = self.version("--version")
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = result.stdout.splitlines()
        self.assertEqual(lines[6], f"version {VERSION}", lines)
        self.assertEqual(lines[8:], ["Copilot Agentic Harness", f"Released {REGISTRY['released']}", f"Copyright (c) {REGISTRY['released'][:4]} {REGISTRY['copyright']}", "Contributors: " + ", ".join(REGISTRY["contributors"])])
        self.assertEqual(self.version("--short", "--version").stdout.strip(), f"harness {VERSION}")  # the order does not matter
        self.edit_json(".harness/registry.json", lambda data: [data.pop(key) for key in ("released", "copyright", "contributors")])
        bare = self.version("--version").stdout.splitlines()
        self.assertEqual(bare[8:], ["Copilot Agentic Harness"])  # the three fields are optional
        self.edit_json(".harness/registry.json", lambda data: data.update(released="October 2026"))
        self.assertEqual(self.version("--version").returncode, 1)

    def test_version_follows_the_registry_and_the_registry_needs_it_in_the_x_y_z_form(self) -> None:
        self.edit_json(".harness/registry.json", lambda data: data.update(version="2.3.4"))
        self.assertEqual(self.version().stdout.strip(), "harness 2.3.4")
        self.edit_json(".harness/registry.json", lambda data: data.update(version="v2"))
        self.assertEqual(self.version().returncode, 1)
        self.assertNotEqual(self.doctor().returncode, 0)

    def test_a_broken_registry_does_not_break_the_other_commands(self) -> None:
        (self.root / ".harness" / "registry.json").write_text("{", encoding="utf-8")
        self.assertEqual(self.version().returncode, 1)
        result = self.doctor()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("registry.json", result.stdout)

    def test_the_real_repository_passes(self) -> None:
        result = subprocess.run(
            [sys.executable, str(CLI), "doctor"],
            text=True,
            encoding="utf-8",
            capture_output=True,
            env={key: value for key, value in os.environ.items() if key != "HARNESS_ROOT"},
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_a_deleted_registered_file_is_an_error(self) -> None:
        (self.root / ".harness" / "tests" / "test_tasklife.py").unlink()
        result = self.doctor()
        self.assertEqual(result.returncode, 1)
        self.assertIn("test_tasklife.py", result.stdout)

    def test_a_deleted_registered_directory_is_an_error(self) -> None:
        shutil.rmtree(self.root / ".github" / "skills" / "harness-my-task")
        result = self.doctor()
        self.assertEqual(result.returncode, 1)
        self.assertIn("harness-my-task", result.stdout)

    def test_a_deleted_engine_file_is_an_error(self) -> None:
        (self.root / ".harness" / "engine" / "adapters" / "copilot_vscode.py").unlink()
        self.assertEqual(self.doctor().returncode, 1)

    def test_a_second_hook_config_is_an_error(self) -> None:
        shutil.copy(self.root / ".github" / "hooks" / "harness.json", self.root / ".github" / "hooks" / "extra.json")
        result = self.doctor()
        self.assertEqual(result.returncode, 1)
        self.assertIn("只保留一份", result.stdout)

    def test_a_hook_entry_that_does_not_start_launch_py_is_an_error(self) -> None:
        def change(data: dict) -> None:
            data["hooks"]["PreToolUse"][0]["args"] = ["-S", "something_else.py"]

        self.edit_json(".github/hooks/harness.json", change)
        self.assertEqual(self.doctor().returncode, 1)

    def test_a_hook_entry_that_starts_another_program_is_an_error(self) -> None:
        for key, value in (("exec", "python3"), ("exec", "py"), ("cwd", ".harness")):
            with self.subTest(key=key, value=value):
                def change(data: dict, key: str = key, value: str = value) -> None:
                    data["hooks"]["Stop"][0][key] = value

                self.edit_json(".github/hooks/harness.json", change)
                self.assertEqual(self.doctor().returncode, 1)
                shutil.copy(REPO / ".github" / "hooks" / "harness.json", self.root / ".github" / "hooks" / "harness.json")

    def test_a_shell_command_beside_exec_is_an_error_because_copilot_skips_the_entry(self) -> None:
        for key in ("command", "windows", "bash", "powershell"):
            with self.subTest(key):
                def change(data: dict, key: str = key) -> None:
                    data["hooks"]["PreToolUse"][0][key] = "python .harness/engine/launch.py"

                self.edit_json(".github/hooks/harness.json", change)
                result = self.doctor()
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn(f"不能有 `{key}`", result.stdout)
                shutil.copy(REPO / ".github" / "hooks" / "harness.json", self.root / ".github" / "hooks" / "harness.json")

    def test_a_missing_event_in_the_hook_config_is_an_error(self) -> None:
        def change(data: dict) -> None:
            del data["hooks"]["SubagentStop"]

        self.edit_json(".github/hooks/harness.json", change)
        result = self.doctor()
        self.assertEqual(result.returncode, 1)
        self.assertIn("SubagentStop", result.stdout)

    def test_an_event_nobody_needs_is_only_a_warning(self) -> None:
        def change(data: dict) -> None:
            data["hooks"]["PreCompact"] = data["hooks"]["Stop"]

        self.edit_json(".github/hooks/harness.json", change)
        result = self.doctor()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("[WARN]", result.stdout)

    def test_a_broken_policy_is_an_error(self) -> None:
        def change(data: dict) -> None:
            data["fetch"]["max_files"] = "two"

        self.edit_json(".harness/policies/task.json", change)
        result = self.doctor()
        self.assertEqual(result.returncode, 1)
        self.assertIn("task.json", result.stdout)

    def test_a_broken_override_is_caught_by_the_same_check(self) -> None:
        (self.root / ".harness" / "policies" / "task.override.json").write_text(
            json.dumps({"review": {"max_n": "many"}}), encoding="utf-8"
        )
        self.assertEqual(self.doctor().returncode, 1)

    # --- interpreter and cross-platform text -----------------------------------------------------

    def test_a_missing_interpreter_is_an_error_that_says_what_it_costs(self) -> None:
        result = self.doctor(PATH=str(self.root / ".harness" / "bin"))  # the launcher is there, python is not
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("PATH 里找不到 `python", result.stdout)
        self.assertIn("所有工具调用都会被拒", result.stdout)

    @unittest.skipIf(os.name == "nt", "a fake interpreter as a shell script")
    def test_an_interpreter_that_is_found_but_does_not_run_is_an_error(self) -> None:
        fake = self.root / "fakebin"
        fake.mkdir()
        (fake / "python3").write_text("#!/bin/sh\nexit 9\n", encoding="utf-8")
        (fake / "python3").chmod(0o755)
        result = self.doctor(PATH=str(fake) + os.pathsep + str(self.root / ".harness" / "bin"))
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("不能执行：退出码 9", result.stdout)

    # --- is the hook really running ---------------------------------------------------------------

    def write_log(self, rows: list, name: str = "s1") -> None:
        folder = self.root / ".harness" / "runtime" / "logs" / "vscode"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{name}.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")

    @staticmethod
    def call(days_ago: float = 0.0, ms: float = 25.0, engine: str = "cli", event: str = "PreToolUse") -> dict:
        at = (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat()
        return {"at": at, "event": event, "engine": engine, "ms": ms, "session_id": "s1", "surface": "vscode"}

    def test_no_hook_call_yet_is_a_warning_that_says_how_to_check(self) -> None:
        result = self.doctor()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("[WARN]  还没有任何 Hook 调用记录", result.stdout)
        self.assertIn("Reload Window", result.stdout)

    def test_a_recent_hook_call_says_when_which_session_kind_and_how_fast_the_gate_is(self) -> None:
        self.write_log([self.call(ms=20), self.call(ms=40), self.call(ms=30)])
        result = self.doctor()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("[OK]    Hook 最近一次被调用", result.stdout)
        self.assertIn("[OK]    最近的会话是 Copilot（SDK）会话", result.stdout)
        self.assertIn("[OK]    gate 最近 3 次调用：一般 30 毫秒，最慢 40 毫秒（超时是 600 秒）", result.stdout)

    def test_a_hook_that_was_last_called_long_ago_is_a_warning(self) -> None:
        self.write_log([self.call(days_ago=9)])
        result = self.doctor()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("（9 天前）", result.stdout)
        self.assertIn("Reload Window", result.stdout)

    def test_a_gate_close_to_the_timeout_is_a_warning_because_a_slow_hook_refuses_the_call(self) -> None:
        self.write_log([self.call(ms=25), self.call(ms=301000)])
        result = self.doctor()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("最慢 301000 毫秒", result.stdout)
        self.assertIn("还没判完就自己拒绝这次调用", result.stdout)
        self.assertIn("在超时前 60 秒还没判完", result.stdout)  # since the hook's own deadline a slow hook refuses; only a hook process that never answered lets the call through
        self.assertIn("到超时还完全没有回答，调用才会被放行", result.stdout)

    def test_the_gate_is_measured_against_the_timeout_of_the_hook_config(self) -> None:
        def change(data: dict) -> None:
            for entry in data["hooks"]["PreToolUse"]:
                entry["timeout"] = entry["timeoutSec"] = 5

        self.edit_json(".github/hooks/harness.json", change)
        self.write_log([self.call(ms=3000)])
        result = self.doctor()
        self.assertIn("（超时是 5 秒）。离超时太近", result.stdout)

    def test_a_hook_timeout_under_the_least_is_an_error_because_a_timeout_lets_the_call_through(self) -> None:
        def change(data: dict) -> None:
            for entry in data["hooks"]["PreToolUse"]:
                entry["timeout"] = entry["timeoutSec"] = 30

        self.edit_json(".github/hooks/harness.json", change)
        result = self.doctor()
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("超时是 30 秒，至少要 600 秒", result.stdout)

    def test_the_shipped_hook_config_waits_long_enough(self) -> None:
        result = self.doctor()
        self.assertNotIn("至少要 600 秒", result.stdout)

    def copilot_record(self, rows: list, session: str = "s1") -> Path:
        home = self.root / "copilot-home"
        folder = home / "session-state" / session
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "events.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        return home

    @staticmethod
    def hook_end(kind: str, seconds: int = 0, stamp: str = "2026-11-24T17:00:00.000Z", invocation: str = "h") -> dict:
        data = {"hookInvocationId": invocation, "hookType": kind, "success": not seconds}
        if seconds:
            data["error"] = {"message": f"HookTimeoutError: Hook command timed out after {seconds} seconds: python .harness/engine/launch.py"}
        row = {"type": "hook.end", "data": data, "timestamp": stamp}
        if not stamp:
            del row["timestamp"]
        return row

    @staticmethod
    def hook_start(invocation: str, *tools: str) -> dict:
        """The row that tells which calls a preToolUse hook was asked about (the arguments are in it; doctor takes the names only)."""
        calls = [{"id": f"c{number}", "name": name, "args": {"path": "/secret/place"}} for number, name in enumerate(tools)]
        return {"type": "hook.start", "data": {"hookInvocationId": invocation, "hookType": "preToolUse", "input": {"toolCalls": calls}}, "timestamp": "2026-11-24T16:59:00.000Z"}

    def test_hooks_copilot_stopped_waiting_for_are_an_error_with_the_calls_that_ran_ungated(self) -> None:
        self.write_log([self.call()])
        home = self.copilot_record([self.hook_end("preToolUse", 600), self.hook_end("preToolUse", 600), self.hook_end("postToolUse", 600), self.hook_end("preToolUse")])
        result = self.doctor(COPILOT_HOME=str(home))
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("在 600 秒超时后不再等 Hook：postToolUse 1, preToolUse 2。有 2 个调用没经过 gate", result.stdout)

    # (1.8.x) VS Code 1.148: the agent host runs the hooks only in a folder it holds as trusted; elsewhere every hook "ends" in milliseconds with no answer.
    def idle_session(self, began: str = "2026-11-25T14:10:15.000Z", took_ms: int = 5, said: bool = False, cwd: str = "", session: str = "idle") -> Path:
        def pair(kind: str, number: int, output: bool = False) -> list:
            end = {"hookInvocationId": f"i{number}", "hookType": kind, "success": True}
            if output:
                end["output"] = {"additionalContext": "Current session id: x"}
            return [{"type": "hook.start", "data": {"hookInvocationId": f"i{number}", "hookType": kind, "input": {}}, "timestamp": f"2026-11-25T14:10:{20 + number}.000Z"},
                    {"type": "hook.end", "data": end, "timestamp": f"2026-11-25T14:10:{20 + number}.{took_ms:03d}Z"}]

        rows = [{"type": "session.start", "data": {"copilotVersion": "1.0.114", "context": {"cwd": cwd or str(self.root)}}, "timestamp": began}]
        rows += pair("sessionStart", 0, said) + pair("userPromptSubmitted", 1, said) + pair("preToolUse", 2) + pair("postToolUse", 3) + pair("preToolUse", 4)
        return self.copilot_record(rows, session)

    def trust(self, state: str, at: float) -> None:
        folder = self.root / ".harness" / "runtime" / "agent-host"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "trust.json").write_text(json.dumps({"state": state, "at": at}), encoding="utf-8")

    BEGAN = 1795615815.0  # 2026-11-25T14:10:15Z

    def test_hooks_that_ended_in_milliseconds_with_no_answer_are_an_error(self) -> None:
        result = self.doctor(COPILOT_HOME=str(self.idle_session()))
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("没有一个真的运行：5 个 Hook", result.stdout)
        self.assertIn("其中 2 个在工具调用之前", result.stdout)

    def test_hooks_that_answered_are_fine(self) -> None:
        result = self.doctor(COPILOT_HOME=str(self.idle_session(took_ms=300, said=True)))
        self.assertNotIn("没有一个真的运行", result.stdout)
        self.assertIn("Hook 有回答", result.stdout)

    def test_quick_hooks_with_an_answer_and_slow_hooks_without_are_not_idle(self) -> None:
        for home in (self.idle_session(said=True), self.idle_session(took_ms=400)):
            result = self.doctor(COPILOT_HOME=str(home))
            self.assertNotIn("没有一个真的运行", result.stdout)

    def test_a_session_of_another_folder_is_not_read(self) -> None:
        result = self.doctor(COPILOT_HOME=str(self.idle_session(cwd=str(self.root.parent / "elsewhere"))))
        self.assertNotIn("没有一个真的运行", result.stdout)
        self.assertNotIn("Hook 有回答", result.stdout)

    def test_an_idle_session_from_before_the_board_declared_trust_is_a_warning(self) -> None:
        home = self.idle_session()
        self.trust("declared", self.BEGAN + 60)
        result = self.doctor(COPILOT_HOME=str(home))
        self.assertRegex(result.stdout, r"\[WARN\]\s+在看板声明这个文件夹受信任之前")
        self.assertNotIn("最新的会话里 Copilot 调用了 Hook", "".join(line for line in result.stdout.splitlines() if line.startswith("[ERROR]")))

    def test_an_idle_session_after_the_declaration_a_refused_one_and_a_broken_record_stay_errors(self) -> None:
        home = self.idle_session()
        for state, at in (("declared", self.BEGAN - 60), ("refused", self.BEGAN + 60), ("declared", 9e12), ("declared", True), ("yes", self.BEGAN + 60)):
            self.trust(state, at)
            result = self.doctor(COPILOT_HOME=str(home))
            self.assertRegex(result.stdout, r"\[ERROR\]\s+最新的会话里", (state, at))
        (self.root / ".harness" / "runtime" / "agent-host" / "trust.json").write_text("{not json", encoding="utf-8")
        self.assertRegex(self.doctor(COPILOT_HOME=str(home)).stdout, r"\[ERROR\]\s+最新的会话里")

    # (1.8.x, F13) A timed-out preToolUse hook is a record of the past: the person acknowledges what they have seen, and only that.

    def ack_env(self) -> dict:
        return {"HARNESS_INTEGRITY_DIR": str(self.root / "integrity-home")}

    def acknowledge(self, *events: str, clock: float = None) -> None:
        """Store acknowledged events: `(identity, time as written)` pairs written as `"s1:h1@2026-11-24T17:00:00.000Z"`."""
        from unittest import mock

        sys.path.insert(0, str(ENGINE))
        from core import copilot_events, hookack

        with mock.patch.dict(os.environ, self.ack_env()), mock.patch.object(hookack, "now", **({"return_value": clock} if clock is not None else {"side_effect": time.time})):
            hookack.acknowledge(self.root, [{"id": item.split("@")[0], "at": copilot_events.seconds(item.split("@")[1])} for item in events])

    def timed_out_record(self, *more: dict) -> Path:
        self.write_log([self.call()])
        return self.copilot_record([self.hook_start("h1", "view", "view", "edit"), self.hook_end("preToolUse", 600, invocation="h1"), *more])

    def test_an_unacknowledged_pretooluse_timeout_is_an_error_with_its_time_and_calls(self) -> None:
        home = self.timed_out_record()
        result = self.doctor(COPILOT_HOME=str(home), **self.ack_env())
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("最新一次在 2026-11-24 17:00:00 UTC。没经过 gate 就执行的调用：view 2, edit 1", result.stdout)
        self.assertIn("harness doctor --accept-hooks", result.stdout)
        self.assertNotIn("/secret/place", result.stdout, "names of the calls only, never their arguments")
        self.assertNotIn("[MARK]", result.stdout, "the mark is for the board's own run")

    def test_an_acknowledged_timeout_is_a_warning_with_its_details_and_doctor_does_not_fail(self) -> None:
        home = self.timed_out_record()
        self.acknowledge("s1:h1@2026-11-24T17:00:00.000Z")
        result = self.doctor(COPILOT_HOME=str(home), **self.ack_env())
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertNotIn("[ERROR]", result.stdout)
        self.assertIn("[WARN]  你已确认：Copilot 不再等 preToolUse Hook 时，有 1 个调用没经过 gate 就执行了。最新一次在 2026-11-24 17:00:00 UTC。调用：view 2, edit 1", result.stdout)
        self.assertNotIn("没有 Hook 超时", result.stdout, "never an OK line for a timeout that happened")

    def test_a_newer_timeout_after_the_acknowledgement_is_an_error_again(self) -> None:
        home = self.timed_out_record(self.hook_end("preToolUse", 600, stamp="2026-11-24T17:00:01.000Z", invocation="h2"))
        self.acknowledge("s1:h1@2026-11-24T17:00:00.000Z")
        result = self.doctor(COPILOT_HOME=str(home), **self.ack_env())
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("[ERROR]", result.stdout)
        self.assertIn("有 1 个调用没经过 gate", result.stdout)  # only the newer one is counted as an error
        self.assertIn("[WARN]  你已确认", result.stdout)  # the one the person saw is still said

    def test_an_event_without_a_readable_time_stays_an_error_after_an_acknowledgement(self) -> None:
        from unittest import mock

        sys.path.insert(0, str(ENGINE))
        from core import hookack

        for stamp in ("", "yesterday"):
            home = self.timed_out_record(self.hook_end("preToolUse", 600, stamp=stamp, invocation="h3"))
            self.acknowledge("s1:h1@2026-11-24T17:00:00.000Z")
            with mock.patch.dict(os.environ, self.ack_env()):  # even an acknowledgement that names the unreadable event
                file = hookack.path_of(self.root)
                data = json.loads(file.read_text(encoding="utf-8"))
                data["events"].append({"id": "s1:h3", "at": 0})
                file.write_text(json.dumps(data), encoding="utf-8")
            result = self.doctor(COPILOT_HOME=str(home), **self.ack_env())
            self.assertEqual(result.returncode, 1, (stamp, result.stdout))
            self.assertIn("[ERROR]", result.stdout)
            self.assertIn("[WARN]  你已确认", result.stdout)  # the readable one was acknowledged, the unreadable one was not
            self.assertNotIn("--accept-hooks", result.stdout, "an event with no time cannot be acknowledged: the line does not offer it")

    def test_a_broken_acknowledgement_file_changes_nothing(self) -> None:
        home = self.timed_out_record()
        self.acknowledge("s1:h1@2026-11-24T17:00:00.000Z")
        sys.path.insert(0, str(ENGINE))
        from unittest import mock

        from core import hookack

        good = {"version": 2, "events": [{"id": "s1:h1", "at": 1}], "at": "2026-11-24T18:00:00+00:00"}
        for text in ("{not json", "[]", '{"until": "not a time"}', '{"until": 5}', "", '{"until": "2026-11-24T17:00:00.000Z"}',  # the old file: a time only
                     json.dumps({**good, "version": 1}), json.dumps({**good, "events": "s1:h1"}), json.dumps({**good, "at": "2999-01-01T00:00:00+00:00"}), json.dumps({**good, "at": "x"}),
                     json.dumps({**good, "events": [{"id": "s1:h1", "at": 10 ** 400}]})):  # a number float() cannot hold: read() must say "none", not raise (a raise made the whole check a warning)
            with mock.patch.dict(os.environ, self.ack_env()):
                hookack.path_of(self.root).write_text(text, encoding="utf-8")
            result = self.doctor(COPILOT_HOME=str(home), **self.ack_env())
            self.assertEqual(result.returncode, 1, (text, result.stdout))
            self.assertNotIn("你已确认", result.stdout)

    def test_the_boards_run_hands_the_newest_time_to_its_button(self) -> None:
        home = self.timed_out_record(self.hook_end("preToolUse", 600, stamp="2026-11-24T17:05:00.000Z", invocation="h2"))
        result = self.doctor(COPILOT_HOME=str(home), HARNESS_DOCTOR_TOPICS="1", **self.ack_env())
        self.assertIn('[MARK]  hook-timeouts ["s1:h1","s1:h2"]', result.stdout)
        self.assertNotIn("--accept-hooks", result.stdout, "no command text on the board")
        self.acknowledge("s1:h1@2026-11-24T17:00:00.000Z", "s1:h2@2026-11-24T17:05:00.000Z")
        result = self.doctor(COPILOT_HOME=str(home), HARNESS_DOCTOR_TOPICS="1", **self.ack_env())
        self.assertNotIn("[MARK]", result.stdout)
        self.assertIn("[WARN:hooks] 你已确认", result.stdout)

    def test_accept_hooks_is_refused_without_a_person_and_a_person_writes_what_the_record_holds(self) -> None:
        from io import StringIO
        from contextlib import redirect_stdout
        from unittest import mock

        home = self.timed_out_record()
        done = subprocess.run([sys.executable, str(CLI), "doctor", "--accept-hooks"], text=True, encoding="utf-8", capture_output=True, stdin=subprocess.DEVNULL,
                              env=self.env(COPILOT_HOME=str(home), **self.ack_env()), check=False)
        self.assertNotEqual(done.returncode, 0)
        self.assertFalse((self.root / "integrity-home").exists(), "nothing was written")
        sys.path.insert(0, str(ENGINE))
        import doctor
        from core import hookack

        out = StringIO()
        with mock.patch.dict(os.environ, {**self.ack_env(), "COPILOT_HOME": str(home), "HARNESS_LANGUAGE": "en"}), mock.patch("core.approval.require_person"), \
                mock.patch.object(doctor, "session_files", return_value=[("vscode", self.root / ".harness" / "runtime" / "logs" / "vscode" / "s1.jsonl")]), redirect_stdout(out):
            doctor.run(self.root, accept_hooks=True)
            kept = hookack.read(self.root)
        self.assertIn("2026-11-24T17:00:00.000Z", out.getvalue())  # the language of the words is the person's setting; the time it says is not
        first = out.getvalue().splitlines()[0]
        self.assertTrue("2026-11-24 17:00:00 UTC" in first and "view 2, edit 1" in first, "the events it stores are the events it prints")
        self.assertEqual([item["id"] for item in kept["events"]], ["s1:h1"])
        self.assertTrue(kept["at"] and kept["via"] == "terminal")
        with mock.patch.dict(os.environ, self.ack_env()):
            self.assertEqual(hookack.path_of(self.root).parent, self.root / "integrity-home", "kept beside the integrity list, outside the workspace's own files")

    def test_the_board_cannot_acknowledge_a_timeout_it_was_not_shown(self) -> None:
        from unittest import mock

        sys.path.insert(0, str(ENGINE))
        import doctor
        from core import hookack

        home = self.timed_out_record(self.hook_end("preToolUse", 600, stamp="2026-11-24T17:05:00.000Z", invocation="h2"))
        with mock.patch.dict(os.environ, {**self.ack_env(), "COPILOT_HOME": str(home)}):
            with self.assertRaises(ValueError):
                doctor.acknowledge_hooks(self.root, ["s1:h1"])  # the page showed the older one
            self.assertIsNone(hookack.read(self.root))
            done = doctor.acknowledge_hooks(self.root, ["s1:h1", "s1:h2", "s1:never-there"], via="board")
            self.assertEqual(hookack.acked_ids(self.root), {"s1:h1", "s1:h2"}, "only what the record holds and the page showed")
        self.assertEqual(done["until"], "2026-11-24T17:05:00.000Z")

    # (1.8.x, F13 review) Future times, events not a watermark, a list that has to be sent.

    def in_process(self, home: Path, now: float = None, extra: dict = None) -> list:
        """The lines of the hook check run in this process, with the clock set."""
        from unittest import mock

        sys.path.insert(0, str(ENGINE))
        import doctor

        report = doctor.Report()
        with mock.patch.dict(os.environ, {**self.ack_env(), "COPILOT_HOME": str(home), **(extra or {})}), \
                mock.patch.object(doctor, "session_files", return_value=[("vscode", self.root / ".harness" / "runtime" / "logs" / "vscode" / "s1.jsonl")]):
            doctor.check_hook_timeouts(report, self.root, now)
        return report.lines

    def test_an_event_from_the_future_is_always_an_error_and_cannot_be_acknowledged(self) -> None:
        from unittest import mock

        sys.path.insert(0, str(ENGINE))
        import doctor
        from core import copilot_events, hookack

        home = self.timed_out_record()
        at = copilot_events.seconds("2026-11-24T17:00:00.000Z")
        self.acknowledge("s1:h1@2026-11-24T17:00:00.000Z", clock=at + 30)
        self.assertTrue(self.in_process(home, at + 60)[0].startswith("[WARN]"), "four minutes of skew is allowed: the clock of a computer is not exact")
        lines = self.in_process(home, at - 10 * 60)  # now is ten minutes before the event
        self.assertTrue(lines[0].startswith("[ERROR]"), lines)
        self.assertNotIn("--accept-hooks", lines[0], "not offered")
        with mock.patch.dict(os.environ, {**self.ack_env(), "COPILOT_HOME": str(home)}), \
                mock.patch.object(doctor, "session_files", return_value=[("vscode", self.root / ".harness" / "runtime" / "logs" / "vscode" / "s1.jsonl")]), mock.patch.object(hookack, "now", return_value=at - 10 * 60):
            hookack.path_of(self.root).unlink()
            done = doctor.acknowledge_hooks(self.root)
            self.assertEqual((done["n"], done["unread"], done["until"]), (0, 1, ""))
            self.assertIsNone(hookack.read(self.root), "nothing stored")

    def test_an_acknowledgement_made_in_the_future_is_none(self) -> None:
        from unittest import mock

        sys.path.insert(0, str(ENGINE))
        from core import copilot_events, hookack

        home = self.timed_out_record()
        at = copilot_events.seconds("2026-11-24T17:00:00.000Z")
        with mock.patch.dict(os.environ, self.ack_env()), mock.patch.object(hookack, "now", return_value=at + 3600 * 24 * 365):
            hookack.acknowledge(self.root, [{"id": "s1:h1", "at": at}])  # written by a computer whose clock was far ahead
        self.assertTrue(self.in_process(home, at + 60)[0].startswith("[ERROR]"), "its own time is later than now plus five minutes: no acknowledgement")
        self.assertTrue(self.in_process(home, at + 3600 * 24 * 365)[0].startswith("[WARN]"), "and an honest one at its own time is read")

    def test_the_terminal_says_only_the_events_it_really_stored(self) -> None:
        from unittest import mock

        sys.path.insert(0, str(ENGINE))
        import doctor
        from core import hookack

        home = self.timed_out_record(self.hook_end("preToolUse", 600, stamp="2026-11-24T17:05:00.000Z", invocation="h2"))
        with mock.patch.dict(os.environ, {**self.ack_env(), "COPILOT_HOME": str(home), "HARNESS_ROOT": str(self.root)}), mock.patch.object(hookack, "MAX_EVENTS", 1), \
                mock.patch.object(hookack, "now", return_value=time.time()):
            done = doctor.acknowledge_hooks(self.root, via="terminal")
            kept = hookack.acked_ids(self.root)
        self.assertEqual(done["n"], 1, "the file keeps one: one is said")
        self.assertEqual([event["key"] for event in done["events"]], ["s1:h2"], "the newest")
        self.assertEqual(kept, {"s1:h2"})

    def test_an_event_nobody_was_shown_is_an_error_even_when_it_is_older_than_the_one_acknowledged(self) -> None:
        home = self.timed_out_record(self.hook_end("preToolUse", 600, stamp="2026-11-24T16:00:00.000Z", invocation="old"))  # a session that came back into the window
        self.acknowledge("s1:h1@2026-11-24T17:00:00.000Z")
        lines = self.in_process(home)
        self.assertEqual([line[:7] for line in lines], ["[WARN] ", "[ERROR]"], lines)
        self.assertIn("2026-11-24 16:00:00 UTC", lines[1], "the one nobody was shown, not the one acknowledged")

    def test_an_acknowledgement_of_a_time_only_hides_nothing(self) -> None:
        from unittest import mock

        sys.path.insert(0, str(ENGINE))
        from core import hookack

        home = self.timed_out_record()
        with mock.patch.dict(os.environ, self.ack_env()):
            hookack.path_of(self.root).parent.mkdir(parents=True, exist_ok=True)
            hookack.path_of(self.root).write_text(json.dumps({"version": 1, "until": "2999-01-01T00:00:00.000Z", "at": "2026-11-24T18:00:00+00:00"}), encoding="utf-8")
        self.assertTrue(self.in_process(home)[0].startswith("[ERROR]"))

    def test_an_event_without_an_id_is_known_by_its_session_time_and_kind(self) -> None:
        sys.path.insert(0, str(ENGINE))
        from core import hookack

        self.assertEqual(hookack.identity("s1", "h1", ""), "s1:h1")
        self.assertEqual(hookack.identity("s1", "", "2026-11-24T17:00:00.000Z"), "s1|2026-11-24T17:00:00.000Z|preToolUse")
        self.assertIsNone(hookack.identity("s1", "", "yesterday"), "neither an id nor a time")
        self.assertIsNone(hookack.identity("s1", "", ""))
        home = self.timed_out_record(self.hook_end("preToolUse", 600, stamp="2026-11-24T17:07:00.000Z", invocation=""))
        self.assertIn('hook-timeouts ["s1:h1","s1|2026-11-24T17:07:00.000Z|preToolUse"]', self.doctor(COPILOT_HOME=str(home), HARNESS_DOCTOR_TOPICS="1", **self.ack_env()).stdout)
        self.acknowledge("s1|2026-11-24T17:07:00.000Z|preToolUse@2026-11-24T17:07:00.000Z")
        lines = self.in_process(home)
        self.assertEqual([line[:7] for line in lines], ["[WARN] ", "[ERROR]"], "only the one that was shown")

    def test_the_stored_set_is_bounded_to_the_newest_events(self) -> None:
        from unittest import mock

        sys.path.insert(0, str(ENGINE))
        from core import hookack

        with mock.patch.dict(os.environ, self.ack_env()):
            for start in (0, 150):
                hookack.acknowledge(self.root, [{"id": f"s:{number}", "at": 1000.0 + number} for number in range(start, start + 150)])
            ids = hookack.acked_ids(self.root)
        self.assertEqual((len(ids), "s:299" in ids, "s:100" in ids, "s:99" in ids), (200, True, True, False))

    def test_timeouts_of_hooks_that_decide_nothing_are_a_warning(self) -> None:
        self.write_log([self.call()])
        home = self.copilot_record([self.hook_end("postToolUse", 600), self.hook_end("userPromptSubmitted", 600), self.hook_end("preToolUse")])
        result = self.doctor(COPILOT_HOME=str(home))
        self.assertNotIn("[ERROR]", result.stdout)
        self.assertIn("[WARN]  最近 1 个会话里，Copilot 在 600 秒超时后不再等 Hook：postToolUse 1, userPromptSubmitted 1。没有调用绕过 gate", result.stdout)

    def test_timeouts_under_an_older_shorter_limit_are_a_warning(self) -> None:
        self.write_log([self.call()])
        home = self.copilot_record([self.hook_end("preToolUse", 30)])
        result = self.doctor(COPILOT_HOME=str(home))
        self.assertIn("[WARN]  最近 1 个会话里，有 Hook 在以前较短的超时下被放弃：preToolUse 1", result.stdout)

    def test_no_timeout_in_the_record_is_ok(self) -> None:
        self.write_log([self.call()])
        home = self.copilot_record([self.hook_end("preToolUse")])
        result = self.doctor(COPILOT_HOME=str(home))
        self.assertIn("最近 1 个会话里没有 Hook 超时（超时 600 秒", result.stdout)

    def test_a_local_session_is_a_warning(self) -> None:
        self.write_log([self.call(engine="legacy")])
        result = self.doctor()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("[WARN]  最近的会话是 Local 会话", result.stdout)

    def test_without_the_observe_module_the_hook_activity_is_not_checked(self) -> None:
        self.edit_json(".harness/registry.json", lambda data: data["modules"]["observe"].update(enabled=False))
        self.assertNotIn("hook 调用记录", self.doctor().stdout)

    def test_the_short_command_must_be_in_path(self) -> None:
        """M9-5: every command an agent is given starts with `harness`."""
        fine = self.doctor()
        self.assertIn("[OK]    短命令 `harness` 在 PATH 里", fine.stdout)
        empty = self.root / "empty-path"
        empty.mkdir()
        missing = self.doctor(PATH=str(empty))
        self.assertEqual(missing.returncode, 1)
        self.assertIn("[ERROR] PATH 里找不到短命令 `harness`", missing.stdout)
        self.assertIn(str(self.root / ".harness" / "bin"), missing.stdout)  # the folder to add
        self.assertIn("看板右上角的账号菜单", missing.stdout)  # (1.8.39) Settings moved from the gear to the account menu

    @unittest.skipIf(os.name == "nt", "a shell script as a stand-in launcher")
    def test_a_launcher_of_another_copy_is_a_warning(self) -> None:
        other = self.root / "other-bin"
        other.mkdir()
        (other / "harness").write_text("#!/bin/sh\n", encoding="utf-8")
        (other / "harness").chmod(0o755)
        result = self.doctor(PATH=str(other) + os.pathsep + os.environ.get("PATH", "").replace(str(Path.home() / "bin"), ""))
        self.assertIn("不是这个仓库的 `.harness/bin/`", result.stdout)
        self.assertEqual(result.returncode, 0, result.stdout)

    @unittest.skipIf(os.name == "nt", "the shell launcher; harness.cmd follows the same steps")
    def test_a_copy_of_the_launcher_in_a_fixed_folder_works_and_doctor_accepts_it(self) -> None:
        """A fixed folder in PATH holds a copy of the launcher, so a new version never needs a PATH change."""
        fixed = self.root / "fixed-bin"
        fixed.mkdir()
        shutil.copy(self.root / ".harness" / "bin" / "harness", fixed / "harness")
        (fixed / "harness").chmod(0o755)
        outside_dir = tempfile.TemporaryDirectory()  # not under the repository copy, or the upward search would find it
        self.addCleanup(outside_dir.cleanup)
        outside = Path(outside_dir.name).resolve()

        def run(cwd: Path, **extra: str) -> "subprocess.CompletedProcess[str]":
            env = {key: value for key, value in os.environ.items() if key not in ("HARNESS_ROOT", "HARNESS_HOME")}
            return subprocess.run([str(fixed / "harness"), "--version", "--short"], cwd=cwd, capture_output=True, text=True, check=False, env={**env, **extra})

        inside = run(self.root / ".harness")  # inside a repository: that one is used
        self.assertEqual((inside.returncode, inside.stdout.strip()), (0, f"harness {VERSION}"), inside.stderr)
        lost = run(outside)  # outside every repository, the copy has no repository of its own
        self.assertEqual(lost.returncode, 1)
        self.assertIn("not inside a harness repository", lost.stderr)
        self.assertIn("HARNESS_HOME", lost.stderr)
        homed = run(outside, HARNESS_HOME=str(self.root))
        self.assertEqual((homed.returncode, homed.stdout.strip()), (0, f"harness {VERSION}"), homed.stderr)
        wrong = run(outside, HARNESS_HOME=str(outside))  # a folder that is no repository: the same message
        self.assertEqual(wrong.returncode, 1)
        self.assertIn("not inside a harness repository", wrong.stderr)
        stripped = os.environ.get("PATH", "").replace(str(Path.home() / "bin"), "")
        same = self.doctor(PATH=str(fixed) + os.pathsep + stripped)
        self.assertIn("是本仓库启动脚本的拷贝", same.stdout)
        self.assertNotIn("[WARN]  PATH 里的 `harness`", same.stdout)
        (fixed / "harness").write_text("#!/bin/sh\n# an old copy\n", encoding="utf-8")
        old = self.doctor(PATH=str(fixed) + os.pathsep + stripped)
        self.assertIn("[WARN]  PATH 里的 `harness`", old.stdout)
        self.assertIn("重新拷一份", old.stdout)

    def test_agent_facing_files_do_not_hard_code_python3(self) -> None:
        """Windows has `python` and often no `python3`. A command written with python3 must say it is for macOS/Linux."""
        offenders = []
        files = list((REPO / ".github").rglob("*.md")) + list((REPO / ".harness" / "contracts").rglob("*.md")) + [REPO / "README.md", REPO / ".workspace" / "README.md"]
        for path in files:
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if "python3 .harness/engine" in line and "macOS/Linux" not in line:
                    offenders.append(f"{path.relative_to(REPO)}:{number}")
        self.assertEqual(offenders, [])

    def test_the_cli_does_not_crash_on_a_pipe_that_cannot_show_chinese(self) -> None:
        result = subprocess.run(
            [sys.executable, str(CLI), "kb", "reads"], capture_output=True, check=False,
            env=self.env(PYTHONIOENCODING="ascii"),
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode("ascii", "replace"))
        self.assertNotIn(b"\\u", result.stdout)
        self.assertIn("只记工具点名的文件", json.loads(result.stdout.decode("utf-8"))["note"])  # UTF-8, not \\uXXXX

    # --- override ---------------------------------------------------------------------------

    def override(self, name: str, data: dict) -> None:
        (self.root / ".harness" / "policies" / f"{name}.override.json").write_text(json.dumps(data), encoding="utf-8")

    def test_no_override_file_is_said_in_one_line(self) -> None:
        self.assertIn("没有 override 文件", self.doctor().stdout)

    def test_an_override_lists_what_it_changed_and_where_each_value_comes_from(self) -> None:
        self.override("gate", {"guardrail_paths+": ["secrets/**"], "circuit_breaker": {"repeat_limit": 5}})
        result = self.doctor()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("gate.override.json：改了 2 处", result.stdout)
        self.assertIn("来自 override：guardrail_paths（追加）", result.stdout)
        self.assertIn("来自 override：circuit_breaker.repeat_limit（替换）", result.stdout)

    def test_replacing_a_whole_array_is_a_warning_that_names_the_plus_form(self) -> None:
        self.override("gate", {"cli_owned_paths": ["x/**"]})
        result = self.doctor()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("整体替换了默认的数组", result.stdout)
        self.assertIn('"cli_owned_paths+"', result.stdout)

    def test_an_override_that_drops_a_core_guardrail_is_an_error(self) -> None:
        self.override("gate", {"guardrail_paths": ["docs/**"]})
        result = self.doctor()
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("core guardrails cannot be removed", result.stdout)

    def test_an_override_with_no_policy_to_override_is_an_error(self) -> None:
        self.override("nothing", {"a": 1})
        result = self.doctor()
        self.assertEqual(result.returncode, 1)
        self.assertIn("找不到它要覆盖的 nothing.json", result.stdout)

    def test_an_override_of_an_override_is_an_error(self) -> None:
        self.override("gate", {"circuit_breaker": {"repeat_limit": 5}})
        (self.root / ".harness" / "policies" / "gate.override.override.json").write_text("{}", encoding="utf-8")
        result = self.doctor()
        self.assertEqual(result.returncode, 1)
        self.assertIn("只有一层", result.stdout)

    def test_a_plus_key_on_a_non_array_is_an_error(self) -> None:
        self.override("gate", {"schema_version+": ["x"]})
        result = self.doctor()
        self.assertEqual(result.returncode, 1)
        self.assertIn("needs an array", result.stdout)

    def kb(self, files: dict) -> None:
        for name, text in files.items():
            path = self.root / "knowledge-base" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")

    def kb_instructions(self, text: str) -> None:
        path = self.root / ".github" / "instructions" / "knowledgebase.instructions.md"
        path.write_text(text, encoding="utf-8")

    def test_an_empty_knowledge_base_is_fine(self) -> None:
        self.kb({"README.md": "# KB\n"})
        result = self.doctor()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("还没有内容", result.stdout)

    def test_a_knowledge_base_without_instructions_is_a_warning(self) -> None:
        self.kb({"README.md": "# KB\n- [a](a/x.md)\n", "a/x.md": "text\n"})
        self.kb_instructions("")  # the copy of this repository's file may have content while a knowledge base is plugged in
        result = self.doctor()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("没有讲知识库的指令文件", result.stdout)

    def test_instructions_with_a_broad_apply_to_are_loaded(self) -> None:
        self.kb({"README.md": "# KB\n- [a](a/x.md)\n", "a/x.md": "text\n"})
        self.kb_instructions("---\napplyTo: '**'\n---\n按 knowledge-base/README.md 的索引读。\n")
        self.write_log([self.call()])  # the hook has run: no warning about that either
        result = self.doctor()
        self.assertIn("会被加载（applyTo 是 **）", result.stdout)
        self.assertEqual([line for line in result.stdout.splitlines() if "[WARN]" in line and "git 仓库" not in line and "护栏文件" not in line and "可选的 Python 包" not in line], [])  # the not-git warning, the integrity warning (a test copy has no accepted list, C13 RE-A L1) and the optional packages (they depend on the Python that runs the test) are other tests

    def test_instructions_linked_from_agents_md_are_loaded(self) -> None:
        self.kb({"README.md": "# KB\n", "a.md": "text\n"})
        self.kb_instructions("---\napplyTo: 'knowledge-base/**'\n---\n按知识库索引读。\n")
        (self.root / "AGENTS.md").write_text("读知识库先看 [规则](.github/instructions/knowledgebase.instructions.md)。\n", encoding="utf-8")
        self.assertIn("AGENTS.md 里有链接", self.doctor().stdout)

    def test_instructions_that_only_apply_inside_the_knowledge_base_are_a_warning(self) -> None:
        self.kb({"README.md": "# KB\n", "a.md": "text\n"})
        self.kb_instructions("---\napplyTo: 'knowledge-base/**'\n---\n按知识库索引读。\n")
        (self.root / ".github" / "copilot-instructions.md").write_text("# Copilot instructions\n", encoding="utf-8")  # the shipped one links it
        result = self.doctor()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("没有让 Copilot 加载它的条件", result.stdout)

    def test_empty_instructions_do_not_count(self) -> None:
        self.kb({"README.md": "# KB\n", "a.md": "text\n"})
        self.kb_instructions("---\napplyTo: '**'\n---\n")
        self.assertIn("没有讲知识库的指令文件", self.doctor().stdout)

    def test_a_knowledge_base_without_a_readme_is_a_warning(self) -> None:
        self.kb({"a.md": "text\n"})
        self.assertIn("没有 README.md", self.doctor().stdout)

    def test_broken_links_in_the_index_are_a_warning(self) -> None:
        self.kb({"README.md": "# KB\n- [ok](a.md)\n- [gone](b/c.md)\n- [web](https://example.com/x)\n- [top](#top)\n", "a.md": "x\n"})
        result = self.doctor()
        self.assertIn("指向不存在文件的链接：b/c.md", result.stdout)
        self.assertNotIn("a.md,", result.stdout)

    def test_a_knowledge_base_that_is_not_a_git_repository_is_a_warning_that_names_the_command(self) -> None:
        self.kb({"README.md": "# KB\n", "a.md": "text\n"})
        result = self.doctor()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("不是 git 仓库：任务能读它，不能更新它", result.stdout)
        self.assertIn("target init-kb", result.stdout)

    def test_a_git_knowledge_base_that_is_not_registered_is_a_warning(self) -> None:
        self.kb({"README.md": "# KB\n", "a.md": "text\n"})
        subprocess.run(["git", "-C", str(self.root / "knowledge-base"), "init", "-q"], check=True, capture_output=True)
        result = self.doctor()
        self.assertIn("[WARN]  knowledge-base/ 是 git 仓库，但没有登记成目标仓库", result.stdout)
        self.assertNotIn("不是 git 仓库：任务能读它", result.stdout)

    def test_a_git_ignored_knowledge_base_is_a_warning(self) -> None:
        self.kb({"README.md": "# KB\n", "a.md": "text\n"})
        (self.root / ".gitignore").write_text("node_modules/\n/knowledge-base/\n", encoding="utf-8")
        self.assertIn(".gitignore 忽略了 knowledge-base/", self.doctor().stdout)

    def test_many_session_logs_are_a_warning_that_names_the_prune_command(self) -> None:
        self.edit_json(".harness/policies/observe.json", lambda data: data.update(warn_session_files=2))
        folder = self.root / ".harness" / "runtime" / "logs" / "vscode"
        folder.mkdir(parents=True)
        for name in ("a", "b", "c"):
            (folder / f"{name}.jsonl").write_text("{}\n", encoding="utf-8")
        result = self.doctor()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("logs prune", result.stdout)

    def test_the_old_shared_call_log_is_a_warning(self) -> None:
        folder = self.root / ".harness" / "runtime" / "logs"
        folder.mkdir(parents=True)
        (folder / "hook-calls.jsonl").write_text("{}\n", encoding="utf-8")
        result = self.doctor()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("hook-calls.jsonl", result.stdout)

    def test_a_bad_registry_is_an_error(self) -> None:
        self.edit_json(".harness/registry.json", lambda data: data["modules"]["task"].update(events=["NotAnEvent"]))
        self.assertEqual(self.doctor().returncode, 1)

    def test_a_missing_registry_is_an_error(self) -> None:
        (self.root / ".harness" / "registry.json").unlink()
        self.assertEqual(self.doctor().returncode, 1)

    def test_a_gate_policy_without_a_core_guardrail_is_an_error(self) -> None:
        self.edit_json(".harness/policies/gate.json", lambda data: data["guardrail_paths"].remove(".harness/engine/**"))
        result = self.doctor()
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("gate.json 有问题", result.stdout)

    def test_a_disabled_module_is_not_asked_for_events(self) -> None:
        def registry(data: dict) -> None:
            data["modules"]["gate"]["events"].append("PreCompact")
            data["modules"]["gate"]["enabled"] = False

        def hooks(data: dict) -> None:
            data["hooks"]["PreCompact"] = data["hooks"]["Stop"]

        self.edit_json(".harness/registry.json", registry)
        self.edit_json(".github/hooks/harness.json", hooks)
        result = self.doctor()
        self.assertIn("[WARN]", result.stdout)  # PreCompact is no longer needed by the hook config
        self.assertIn("PreCompact", result.stdout)
        self.assertEqual(result.returncode, 0, result.stdout)


class SystemReachTests(unittest.TestCase):
    """1.7.38: `harness doctor` in a terminal no longer calls a connection that passed its Test "not reachable (exit code 127)"."""

    def test_a_connection_is_judged_by_the_board_probe_and_a_hand_written_system_by_its_own_command(self) -> None:
        from unittest import mock

        import doctor

        systems = {"board": {"needs": {"probes": {"dev": "board whoami"}, "launch": "Save the sign-in."}}, "down": {"needs": {"probes": {"dev": "down whoami"}}}, "mine": {"needs": {"probes": {"none": "mine ping"}}}}
        asked: list = []

        def run(command: str, _root: Path = None) -> tuple:
            asked.append(command)
            return 0, "ok"

        with tempfile.TemporaryDirectory() as folder, mock.patch("core.connections.listed", return_value={"board": {}, "down": {}}), \
                mock.patch("core.connections.probe_lines", return_value={"board:dev": {"state": "ok"}, "down:dev": {"state": "failed"}}), mock.patch("modules.gate.external.run_probe", side_effect=run):
            found = doctor.system_reach(Path(folder), systems)
        self.assertEqual(list(found), ["board", "down", "mine"])
        self.assertEqual((found["board"]["reachable"], found["down"]["reachable"], found["mine"]["reachable"]), (True, False, True))
        self.assertEqual(asked, ["mine ping"])  # a connection is not run again in the bare terminal
        self.assertIn("failed", found["down"]["why"])

    def test_connections_with_no_sign_in_kept_are_one_warning_not_one_each(self) -> None:
        """Q16: the cause is the same for all of them; a connection that has a sign-in and still fails keeps its own line."""
        from unittest import mock

        import doctor
        from core import messages

        class Report:
            def __init__(self) -> None:
                self.lines: list = []

            ok = lambda self, text: self.lines.append(("ok", text))  # noqa: E731
            warn = lambda self, text: self.lines.append(("warn", text))  # noqa: E731
            error = lambda self, text: self.lines.append(("error", text))  # noqa: E731

        systems = {name: {"needs": {"probes": {"dev": f"{name} whoami"}}} for name in ("ado", "sql-dev", "sql-ist", "kept", "fine")}
        answers = {name: {"reachable": False, "why": "exit code 1", "launch": "x"} for name in ("ado", "sql-dev", "sql-ist", "kept")}
        answers["fine"] = {"reachable": True, "why": "", "launch": ""}
        messages.reset()
        self.addCleanup(messages.reset)
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {"HARNESS_LANGUAGE": "en"}), mock.patch("core.config.load_policy", return_value={"systems": systems}), mock.patch("modules.gate.external.validate", return_value=[]), \
                mock.patch("modules.gate.external.warnings", return_value=[]), mock.patch("modules.gate.external.reach", return_value=answers), mock.patch("core.connections.listed", return_value={name: {} for name in systems}), \
                mock.patch("core.connections.probe_lines", return_value={}), mock.patch("core.connections.unsigned", return_value=["ado", "sql-dev", "sql-ist", "fine"]):
            report = Report()
            doctor.check_systems(report, Path(folder))
        warned = [text for kind, text in report.lines if kind == "warn"]
        self.assertEqual(len(warned), 2, warned)  # one for the three with no sign-in, one for the one that has a sign-in and still fails
        self.assertTrue(any("kept" in text and "not reachable" in text for text in warned))
        joined = next(text for text in warned if "ado" in text)
        for name in ("ado", "sql-dev", "sql-ist"):
            self.assertIn(name, joined)
        self.assertIn("3 connections", joined)
        self.assertNotIn("fine", joined)  # reachable from here: no warning about it
        self.assertEqual([text for kind, text in report.lines if kind == "ok" and "reachable" in text], ["Outside system fine is reachable from here (its probe answered)."])


class LayoutTests(unittest.TestCase):
    def test_engine_code_parses_as_python_39(self) -> None:
        for path in sorted([*ENGINE.rglob("*.py"), *(REPO / ".harness" / "examples").rglob("*.py")]):
            with self.subTest(path.relative_to(REPO).as_posix()):
                ast.parse(path.read_text(encoding="utf-8"), filename=str(path), feature_version=(3, 9))

    @unittest.skipUnless(shutil.which("git") and (REPO / ".git").exists(), "needs the git checkout of the harness")
    def test_every_shipped_file_belongs_to_a_registry_list(self) -> None:
        """A file the registry does not list is checked by no doctor run and owned by no module: new skills get forgotten."""
        registry = json.loads((REPO / ".harness" / "registry.json").read_text(encoding="utf-8"))
        entries = list(registry["engine"]["files"]) + [item for module in registry["modules"].values() for item in module["files"]]
        tracked = subprocess.run(["git", "-C", str(REPO), "ls-files", ".github", ".harness"], capture_output=True, text=True, check=True).stdout.split()
        loose = [path for path in tracked if not any(path == item or (item.endswith("/") and path.startswith(item)) for item in entries)]
        self.assertEqual(loose, [])

    def test_engine_code_uses_only_the_standard_library(self) -> None:
        local = {"core", "adapters", "modules", "doctor", "hook", "hookclient", "hookdeadline", "cli", "integrity"}
        stdlib = {
            "__future__", "argparse", "ast", "bisect", "codecs", "signal", "winreg", "statistics", "base64", "csv", "zipfile", "collections", "contextlib", "copy", "ctypes", "dataclasses", "datetime", "difflib", "hashlib", "hmac", "html", "http", "importlib", "io", "secrets", "threading", "xml",
            "concurrent", "contextvars", "functools", "json", "locale", "math", "msvcrt", "fcntl", "ntpath", "os", "pathlib", "pickle", "posixpath", "pwd", "queue", "random", "re", "select", "shlex", "shutil", "socket", "socketserver", "ssl", "stat", "string", "struct", "subprocess", "sys", "tempfile", "time",
            "traceback", "typing", "unicodedata", "urllib", "uuid", "webbrowser",
            "tkinter",  # optional in some Pythons: only boardsplash, which falls back to the terminal wheel without it
        }
        for path in sorted(ENGINE.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [alias.name.split(".")[0] for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    names = [node.module.split(".")[0]]
                for name in names:
                    with self.subTest(f"{path.name}: {name}"):
                        self.assertTrue(name in local or name in stdlib, name)

    def test_modules_import_only_core(self) -> None:
        """00 section 8.3: a module depends on core/ and on itself, never on another module or on adapters."""
        for path in sorted((ENGINE / "modules").rglob("*.py")):
            own = path.relative_to(ENGINE / "modules").parts[0]
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    root = node.module.split(".")[0]
                    with self.subTest(f"{path.name}: {node.module}"):
                        self.assertFalse(root in {"adapters", "hook", "cli", "doctor"}, node.module)
                        if root == "modules":
                            self.assertEqual(node.module.split(".")[1], own)

    def test_there_is_exactly_one_hook_config_and_the_old_files_are_gone(self) -> None:
        self.assertEqual([p.name for p in (REPO / ".github" / "hooks").glob("*.json")], ["harness.json"])
        for gone in (".tests", ".harness/task-policy", ".github/skills/task-level-policy"):
            self.assertFalse((REPO / gone).exists(), gone)

    def test_skill_directory_names_match_their_name_field_and_use_a_known_prefix(self) -> None:
        for skill in sorted((REPO / ".github" / "skills").glob("*/SKILL.md")):
            text = skill.read_text(encoding="utf-8")
            name = next(line.split(":", 1)[1].strip() for line in text.splitlines() if line.startswith("name:"))
            with self.subTest(skill.parent.name):
                self.assertEqual(name, skill.parent.name)
                self.assertTrue(name.startswith(("harness-", "generic-", "domain-")) or name in LEVEL_ENTRY_SKILLS, name)


if __name__ == "__main__":
    unittest.main()


class BusyComputerTests(unittest.TestCase):
    """1.7.45: the board's own doctor run does not do again what the board checks itself, and a git that gave no answer in time is asked once more."""

    def test_the_boards_run_does_not_probe_the_systems_or_look_for_vscode_and_a_persons_run_does(self) -> None:
        from unittest import mock

        import doctor

        for board, probed in (("1", False), ("", True)):
            report = doctor.Report()
            with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {doctor.TOPICS: board}), mock.patch("modules.gate.external.validate", return_value=[]), \
                    mock.patch("modules.gate.external.warnings", return_value=[]), mock.patch("core.config.load_policy", return_value={"systems": {"mine": {}}}), \
                    mock.patch.object(doctor, "system_reach", return_value={}) as reach, mock.patch.object(doctor.ahp, "switched_off", return_value=False), mock.patch.object(doctor.ahp, "find_code", return_value="") as find:
                doctor.check_systems(report, Path(folder))
                doctor.check_vscode(report)
            self.assertEqual((reach.called, find.called), (probed, probed), board)

    def test_the_target_check_reads_files_and_starts_no_git(self) -> None:
        """1.8.13: four git processes per repository took minutes on a work computer and the board's doctor ran out of time; the check reads .git, the refs and HEAD."""
        import doctor
        from unittest import mock

        with tempfile.TemporaryDirectory() as folder:
            repo = Path(folder) / "app"
            (repo / ".git" / "refs" / "heads").mkdir(parents=True)
            (repo / ".git" / "refs" / "heads" / "feature").write_text("abc\n", encoding="utf-8")
            (repo / ".git" / "HEAD").write_text("ref: refs/heads/feature\n", encoding="utf-8")
            (repo / ".git" / "packed-refs").write_text("# pack-refs\n0123 refs/remotes/origin/main\n", encoding="utf-8")
            with mock.patch("subprocess.run", side_effect=AssertionError("no git")), mock.patch("subprocess.Popen", side_effect=AssertionError("no git")):
                self.assertTrue(doctor.base_ref_found(repo, "feature"))
                self.assertTrue(doctor.base_ref_found(repo, "origin/main"))
                self.assertTrue(doctor.base_ref_found(repo, "refs/remotes/origin/main"))
                self.assertFalse(doctor.base_ref_found(repo, "release"))
