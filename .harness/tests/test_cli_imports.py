"""The command line loads only the modules a command needs (1.8.x).

`harness <command>` runs cli.py. Building the parser must not import the modules that do the work (the board server, the link to the agent host, the
task code): each command imports its own when it is dispatched. Every process pays for each file it opens (security software checks them on the work
computer), so the number of modules is what these tests keep down:

  1. after `import cli` and building the parser, the board server, the link to the agent host and the readiness check are not loaded;
  2. dispatching `task list` loads fewer engine modules than a bound a little above what it needs now;
  3. the few values the parser shows from a work module (copied, so the module is not loaded to build the parser) are what the module says;
  4. a work module that cannot be loaded stops its command with the same sentence as a faulty engine file at start, and does not stop the others.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

import support
from support import ENGINE, HarnessTestCase

OWN = ("core", "modules", "doctor", "cli")  # the top names of the engine's own modules
PROBE = """
import json, sys
sys.path.insert(0, {engine!r})
import cli
{body}
print("LOADED " + json.dumps(sorted(m for m in sys.modules if m.split(".")[0] in {own!r})))
"""

# Engine modules loaded to dispatch `task list`: 97 when this was written (1.8.x), 77 after `import cli`. A bound a little above, so that one new import
# is a decision, not an accident; raise it with a reason when a command really needs more.
LIST_BOUND = 105
PARSER_BOUND = 85


class CliImportTests(HarnessTestCase):
    def loaded(self, body: str) -> list:
        """The engine's modules in a fresh process after `body` ran (cli is imported first)."""
        code = PROBE.format(engine=str(ENGINE), body=body, own=OWN)
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, encoding="utf-8", env=self.env, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        lines = [line for line in done.stdout.splitlines() if line.startswith("LOADED ")]
        return json.loads(lines[-1][len("LOADED "):])

    def test_parser_loads_no_work_module(self) -> None:
        found = self.loaded("cli.build_parser()")
        for name in ("modules.task.boardserve", "modules.task.vslink", "modules.task.ready", "modules.task.taskboard", "modules.task.tasklife", "modules.task.task", "modules.gate.wait", "doctor"):
            self.assertNotIn(name, found)
        self.assertLessEqual(len(found), PARSER_BOUND, found)

    def test_task_list_loads_few_modules(self) -> None:
        found = self.loaded("import io, contextlib\nwith contextlib.redirect_stdout(io.StringIO()):\n    code = cli.main(['task', 'list', '--json'])\nassert code == 0, code")
        self.assertIn("modules.task.tasklife", found)
        for name in ("modules.task.boardserve", "modules.task.vslink", "modules.task.ready"):
            self.assertNotIn(name, found)
        self.assertLessEqual(len(found), LIST_BOUND, f"{len(found)} engine modules for `task list`; sorted: {found}")

    def test_values_the_parser_shows_are_the_modules_values(self) -> None:
        from core import kbaudit, kblearn
        from modules.observe import commands as observe_commands
        from modules.task import commands as task_commands, intake, taskboard

        self.assertEqual(task_commands.DEFAULT_REFRESH, taskboard.DEFAULT_REFRESH)
        self.assertEqual(task_commands.PASTE_KINDS, intake.PASTE_KINDS)
        self.assertEqual(
            (observe_commands.PER_TYPE, observe_commands.MIN_SCORE, observe_commands.BATCH, observe_commands.BUDGET, observe_commands.FLOW_DEPTH, observe_commands.FLOW_PATHS),
            (kbaudit.PER_TYPE, kbaudit.MIN_SCORE, kblearn.BATCH, kblearn.BUDGET, kblearn.FLOW_DEPTH, kblearn.FLOW_PATHS),
        )

    def test_a_work_module_that_cannot_load_is_said_clearly(self) -> None:
        copy = self.root / "engine-copy"
        shutil.copytree(ENGINE, copy, ignore=shutil.ignore_patterns("__pycache__"))
        (copy / "modules" / "task" / "tasklife.py").write_text("def broken(:\n", encoding="utf-8")
        broken = self.run_script(copy / "cli.py", "task", "list")
        self.assertEqual(broken.returncode, 1, broken.stderr)
        self.assertIn("the engine cannot load", broken.stderr)
        self.assertIn("tasklife.py", broken.stderr)
        self.assertNotIn("Traceback", broken.stderr)
        again = self.run_script(copy / "cli.py", "user")  # a command that does not use that module goes on
        self.assertNotIn("the engine cannot load", again.stderr)
        helped = self.run_script(copy / "cli.py", "task", "list", "--help")  # the help text is made without it
        self.assertEqual(helped.returncode, 0, helped.stderr)


if __name__ == "__main__":
    unittest.main()
