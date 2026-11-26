"""Stage timings of a hook call (1.8.59): every record of a hook call has `t`, the milliseconds of each stage that was measured, and a local record that asked the service first has `asked`, the nonce of the question.
A call that the service read and did not judge leaves one line in `logs/hookserve.jsonl` with the same nonce. All of it is measured and written down only: the answer of a call is the one it was.
The keys are in `.claude/loops/2026-11-25-hook-concurrency/DESIGN.md` section 1: `pre` `ask` `load` (hook process), `recv` `queue` `check` (service), `integrity` `lock_wait` `lock_hold` `cpu` `since` (`hook.answer`).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Dict, List, Tuple
from unittest import mock

from support import REPO, HarnessTestCase, make_root, payload, pre_tool

import hook
from core import state as state_module
from modules.task import hookserve

SESSION = "ht-1"
CALL = pre_tool(SESSION, "Bash", {"command": "rm -rf /"})  # refused on a plain root: the answer is the same by either way in
SERVICE_KEYS = {"pre", "recv", "queue", "check", "integrity", "lock_wait", "lock_hold", "cpu", "since"}
LOCAL_KEYS = {"pre", "ask", "load", "integrity", "lock_wait", "lock_hold", "cpu", "since"}


def numbers(test: unittest.TestCase, found: Dict[str, Any]) -> None:
    for key, value in found.items():
        test.assertIsInstance(value, (int, float), key)
        test.assertGreaterEqual(value, 0, key)


class Launched(HarnessTestCase):
    """`launch.py` as Copilot starts it, on a copy of the engine, with the service of a board on that root (or none)."""

    def setUp(self) -> None:
        super().setUp()
        shutil.copytree(REPO / ".harness" / "engine", self.root / ".harness" / "engine", ignore=shutil.ignore_patterns("__pycache__"))
        self.ref = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.ref, True)
        make_root(self.ref)
        self.launch = self.root / ".harness" / "engine" / "launch.py"

    def serving(self) -> hookserve.HookService:
        service = hookserve.HookService(self.root, engine=self.root / ".harness" / "engine")
        self.assertTrue(service.start())
        self.addCleanup(service.stop)
        return service

    def drain(self, service: hookserve.HookService) -> None:
        until = time.monotonic() + 10
        while service.busy and time.monotonic() < until:
            time.sleep(0.02)
        self.assertEqual(service.busy, 0)

    def run_launch(self, data: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        done = subprocess.run([sys.executable, "-S", str(self.launch)], input=json.dumps(data), text=True, encoding="utf-8", capture_output=True, check=False, env=self.env)
        self.assertEqual(done.returncode, 0, done.stderr)
        path = self.root / ".harness" / "runtime" / "logs" / "vscode" / f"{data['session_id']}.jsonl"
        return json.loads(done.stdout), json.loads(path.read_text(encoding="utf-8").splitlines()[-1])

    def refusals(self) -> List[Dict[str, Any]]:
        path = self.root / ".harness" / "runtime" / "logs" / hookserve.LOG
        return [json.loads(text) for text in path.read_text(encoding="utf-8").splitlines() if text.strip()] if path.exists() else []


class StageTimes(Launched):
    def test_a_call_the_service_judged_has_the_stages_of_the_service(self) -> None:
        service = self.serving()
        output, row = self.run_launch(CALL)
        self.assertEqual(output, hook.answer(json.dumps(CALL), self.ref))
        self.assertEqual(row["via"], "service")
        self.assertEqual(set(row["t"]), SERVICE_KEYS)
        numbers(self, row["t"])
        self.assertNotIn("asked", row)
        self.drain(service)
        self.assertEqual(self.refusals(), [], "a call the service judged is not in its log of refusals")

    def test_a_call_judged_in_the_hook_process_has_the_stages_of_that_process(self) -> None:
        output, row = self.run_launch(CALL)  # no board
        self.assertEqual(output, hook.answer(json.dumps(CALL), self.ref))
        self.assertEqual((row["via"], row["why"]), ("local", "absent"))
        self.assertEqual(set(row["t"]), LOCAL_KEYS)
        numbers(self, row["t"])
        self.assertNotIn("asked", row, "no question was made: nothing to match")
        self.assertGreater(row["t"]["load"], 0)

    def test_a_call_the_service_refused_is_matched_by_the_nonce(self) -> None:
        service = self.serving()
        (self.root / ".harness" / "engine" / "added-after-start.py").write_text("x = 1\n", encoding="utf-8")  # the engine is not the one the board loaded: `stale`
        output, row = self.run_launch(CALL)
        self.assertEqual(output, hook.answer(json.dumps(CALL), self.ref))
        self.assertEqual((row["via"], row["why"]), ("local", "stale"))
        self.assertEqual(set(row["t"]), LOCAL_KEYS)
        numbers(self, row["t"])
        self.assertRegex(row["asked"], r"^[0-9a-f]{32}$")
        self.assertNotIn("nonce", row, "`nonce` is what doctor matches the service's answers with: a local record has none")
        self.drain(service)
        lines = self.refusals()
        self.assertEqual(len(lines), 1, lines)
        self.assertEqual((lines[0]["nonce"], lines[0]["why"]), (row["asked"], "stale"))
        self.assertEqual(set(lines[0]["t"]), {"recv", "queue"}, "only the stages that were reached")
        numbers(self, lines[0]["t"])

    def test_the_log_of_refusals_is_renamed_when_it_is_over_a_megabyte(self) -> None:
        service = self.serving()
        path = self.root / ".harness" / "runtime" / "logs" / hookserve.LOG
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x" * (hookserve.LOG_LIMIT + 1), encoding="utf-8")
        service.log_refusal({"nonce": "a" * 32, "why": "late", "t": {"recv": 1.0}})
        self.assertEqual(len(self.refusals()), 1)
        self.assertEqual((path.with_name(hookserve.LOG + ".1")).stat().st_size, hookserve.LOG_LIMIT + 1)


class InProcess(HarnessTestCase):
    def rows(self) -> List[Dict[str, Any]]:
        path = self.root / ".harness" / "runtime" / "logs" / "vscode" / f"{SESSION}.jsonl"
        return [json.loads(text) for text in path.read_text(encoding="utf-8").splitlines() if text.strip()]

    def test_a_lock_wait_that_times_out_has_lock_wait_and_no_lock_hold(self) -> None:
        path = state_module.state_path(self.root, "vscode", SESSION)
        with mock.patch.object(state_module, "LOCK_TIMEOUT_SECONDS", 0.3):
            with state_module.state_lock(path):
                output = hook.answer(json.dumps(CALL), self.root, times={"began": time.time()})
        self.assertEqual(output.get("permissionDecision"), "deny", output)
        row = self.rows()[-1]
        self.assertIn("lock_wait", row["t"])
        self.assertGreaterEqual(row["t"]["lock_wait"], 250)
        self.assertNotIn("lock_hold", row["t"])
        numbers(self, row["t"])

    def test_a_payload_without_a_timestamp_has_no_pre_and_no_since_and_the_same_answer(self) -> None:
        bare = {key: value for key, value in CALL.items() if key != "timestamp"}
        with_stamp = hook.answer(json.dumps(CALL), self.root, times={"began": time.time()})
        without = hook.answer(json.dumps(bare), self.root, times={"began": time.time()})
        self.assertEqual(with_stamp, without)
        first, last = self.rows()[-2:]
        self.assertIn("pre", first["t"])
        self.assertIn("since", first["t"])
        self.assertNotIn("pre", last["t"])
        self.assertNotIn("since", last["t"])
        self.assertIn("lock_hold", last["t"])

    def test_the_timestamp_is_read_as_text_with_a_z_and_as_milliseconds_and_never_as_anything_else(self) -> None:
        now = time.time()
        for given in (time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now)) + ".000Z", int(now * 1000), int(now), "2026-11-25T10:00:00+00:00"):
            self.assertIsNotNone(hook.sent_at(json.dumps({"timestamp": given})), given)
        self.assertAlmostEqual(hook.sent_at(json.dumps({"timestamp": int(now * 1000)})), int(now * 1000) / 1000, places=2)
        for given in (None, True, "", "yesterday", [1], {"a": 1}):
            self.assertIsNone(hook.sent_at(json.dumps({"timestamp": given})), given)

    def test_a_measure_that_fails_changes_nothing(self) -> None:
        expected = hook.answer(json.dumps(CALL), self.root)
        with mock.patch.object(hook, "stage_times", side_effect=RuntimeError("no")):
            self.assertEqual(hook.answer(json.dumps(CALL), self.root), expected)
        self.assertNotIn("t", self.rows()[-1])

    def test_a_clock_that_went_back_is_not_a_negative_time(self) -> None:
        future = payload("PreToolUse", SESSION, tool_name="Read", tool_input={"path": "a.txt"}, timestamp=int((time.time() + 3600) * 1000))
        hook.answer(json.dumps(future), self.root, times={"began": time.time() - 5})
        numbers(self, self.rows()[-1]["t"])
        self.assertEqual(self.rows()[-1]["t"]["since"], 0)


if __name__ == "__main__":
    unittest.main()
