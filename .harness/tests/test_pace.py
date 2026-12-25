"""How slow this computer is (1.8.15): `core.pace`, the factor the time limits are multiplied by."""

from __future__ import annotations

import ast
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import support  # noqa: F401 - puts the engine on the path

from core import pace


class PaceTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / ".harness" / "policies").mkdir(parents=True)
        pace.forget()
        self.addCleanup(pace.forget)

    def policy(self, board: dict) -> None:
        (self.root / ".harness" / "policies" / "task.json").write_text(json.dumps({"board": board}), encoding="utf-8")
        pace.forget()

    def test_a_quick_computer_is_one_and_a_very_slow_one_stops_at_the_top(self) -> None:
        self.assertEqual(pace.from_seconds(0.04), 1.0)
        self.assertEqual(pace.from_seconds(0.6), 2.0)
        self.assertEqual(pace.from_seconds(1.5), pace.MAX)
        self.assertEqual(pace.from_seconds(40), pace.MAX)
        for bad in (0, -1, float("nan"), True, "1"):
            self.assertEqual(pace.from_seconds(bad), 1.0)  # type: ignore[arg-type]

    def test_nothing_measured_and_nothing_set_is_one(self) -> None:
        self.assertEqual(pace.info(self.root)["source"], "default")
        self.assertEqual(pace.factor(self.root), 1.0)
        self.assertEqual(pace.scaled(25, self.root), 25.0)

    def test_the_measure_is_kept_and_read_back(self) -> None:
        clock = iter([0.0, 1.2, 10.0, 11.5])

        def run(*_args, **_kwargs):
            return None

        with mock.patch.object(pace.time, "monotonic", side_effect=lambda: next(clock)):
            found = pace.measure_and_save(self.root, run=run)
        self.assertEqual(found["factor"], 4.0)  # the quicker of 1.2 s and 1.5 s, / 0.3
        self.assertEqual(pace.info(self.root)["source"], "measured")
        self.assertEqual(pace.scaled(25, self.root), 100.0)

    def test_a_factor_set_by_hand_wins_and_is_kept_in_bounds(self) -> None:
        (self.root / ".harness" / "runtime").mkdir(parents=True)
        pace.file_of(self.root).write_text(json.dumps({"factor": 3.0}), encoding="utf-8")
        self.policy({"slow_factor": 2})
        self.assertEqual(pace.info(self.root), {"factor": 2.0, "source": "set", "seconds": None, "at": ""})
        self.policy({"slow_factor": 99})
        self.assertEqual(pace.factor(self.root), pace.SET_MAX)
        self.policy({"slow_factor": 0.2})
        self.assertEqual(pace.factor(self.root), 1.0)
        self.policy({"slow_factor": "fast"})
        self.assertEqual(pace.info(self.root)["source"], "measured")

    def test_a_measure_that_cannot_start_or_runs_out(self) -> None:
        def broken(*_args, **_kwargs):
            raise OSError("no python")

        def stuck(*_args, **_kwargs):
            raise subprocess.TimeoutExpired("python", pace.MEASURE_LIMIT)

        self.assertEqual(pace.measure_and_save(self.root, run=broken)["factor"], 1.0)
        self.assertEqual(pace.measure_and_save(self.root, run=stuck)["factor"], pace.MAX)

    def test_a_broken_kept_file_is_one(self) -> None:
        (self.root / ".harness" / "runtime").mkdir(parents=True)
        for text in ("{", "[]", json.dumps({"factor": "x"}), json.dumps({"factor": True})):
            pace.file_of(self.root).write_text(text, encoding="utf-8")
            pace.forget()
            self.assertEqual(pace.factor(self.root), 1.0, text)


class LimitsGrowTests(unittest.TestCase):
    """(2026-12-24) Limits written after 1.8.15 that were not multiplied: a check of a program, a download or a page's wait ended early on a slow computer and told a failure."""

    ENGINE = Path(__file__).resolve().parents[1] / "engine"
    PYTHON = {"core/netway.py": ["WAIT_S"], "core/programs.py": ["PROBE_WAIT"], "core/launchenv.py": ["LOOK_WAIT_S"], "core/updateapply.py": ["NET_SECONDS", "GIT_SECONDS"],
              "core/netdrives.py": ["CONNECT_SECONDS", "TEST_SECONDS", "LOOK_SECONDS", "STARTING_SECONDS"], "modules/task/ready.py": ["MODELS_GRACE"], "modules/task/boardserve.py": ["STOP_DEADLINE"],
              "modules/task/superpower.py": ["AGENT_WAIT", "BIND_WAIT"], "modules/task/superrun.py": ["WAIT_RULES", "WAIT_UNPAUSED"]}
    PAGES = {"actions.js": ["WAIT_MS = 150000"], "desk.js": ["LOCAL_MS = 8000"], "wizard.js": ["setTimeout(done, 15000", "look(100"], "chat.js": ["state.tries < 20"], "help.js": ["LOST_AFTER = 4"],
             "store.js": ["REMOTE_MS = 160000"], "super.js": ["SETTLE_MS = 3000", "tries < 30", "++tries > 14", "++tries > 30", "Date.now() + 90000"]}

    def test_every_use_of_these_limits_is_multiplied(self) -> None:
        for name, words in self.PYTHON.items():
            tree = ast.parse((self.ENGINE / name).read_text(encoding="utf-8"))
            grown = {id(inner) for call in ast.walk(tree) if isinstance(call, ast.Call) and getattr(call.func, "attr", getattr(call.func, "id", "")) in ("scaled", "_grown") for inner in ast.walk(call)}
            for word in words:
                uses = [node for node in ast.walk(tree) if isinstance(node, ast.Name) and node.id == word and isinstance(node.ctx, ast.Load)]
                self.assertTrue(uses, (name, word))
                self.assertEqual([node.lineno for node in uses if id(node) not in grown], [], (name, word))
        for name, texts in self.PAGES.items():
            lines = (self.ENGINE / "modules" / "task" / "web" / name).read_text(encoding="utf-8").splitlines()
            for text in texts:
                self.assertEqual([line for line in lines if text in line and text + " * Math.max(1, Number(DATA.pace) || 1)" not in line], [], (name, text))
                self.assertTrue(any(text in line for line in lines), (name, text))

    def test_the_grown_limit_is_what_the_call_gets(self) -> None:
        from core import agenthost, netway, programs, updateapply

        got: dict = {}

        def run(_command, **options):
            got["probe"] = options["timeout"]
            raise subprocess.TimeoutExpired("x", options["timeout"])

        def connect(_address, timeout=None, **_options):
            got["connect"] = timeout
            raise OSError("no")

        for factor in (1.0, 5.0):
            with mock.patch.object(pace, "factor", return_value=factor):
                self.assertEqual(programs.check(__file__, run=run)["state"], "slow")
                self.assertEqual(got["probe"], programs.PROBE_WAIT * factor)
                with mock.patch.object(netway.launchenv, "proxy_found", return_value=("", "")), mock.patch.object(netway.speednet, "_try", side_effect=OSError("no")) as tried:
                    self.assertEqual(netway.way(Path("."), fresh=True)["state"], "fail")
                self.assertEqual(tried.call_args[0][3], netway.WAIT_S * factor)  # the limit that is handed on, not a clock: a busy computer runs this test too
                with mock.patch.object(agenthost.socket, "create_connection", side_effect=connect):
                    self.assertFalse(agenthost._answers(1))
                self.assertEqual(got["connect"], 2.0 * factor)
                self.assertEqual(updateapply._grown(updateapply.GIT_SECONDS, Path(".")), updateapply.GIT_SECONDS * factor)


class GuardrailsTests(unittest.TestCase):
    def test_the_guardrails_do_not_use_the_factor(self) -> None:
        """A guard that cannot decide refuses; a slow computer does not change that. The hook timeout, the state lock, the retry of a held file and the approval waits stay as written."""
        engine = Path(__file__).resolve().parents[1] / "engine"
        guarded = [engine / "hook.py", engine / "core" / "state.py", engine / "core" / "approvals.py", *sorted((engine / "modules" / "gate").glob("*.py"))]
        for path in guarded:
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("import pace", text, path.name)
            self.assertNotIn("pace.", text.replace("space.", ""), path.name)
        self.assertFalse((engine.parents[1] / ".github" / "hooks").exists(), "no command hook sets a timeout any more")
        import hookdeadline

        self.assertEqual(hookdeadline.LIMIT, 600)


if __name__ == "__main__":
    unittest.main()
