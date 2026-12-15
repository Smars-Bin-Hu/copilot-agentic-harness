"""How the Live tab finds the call that a held command or a row of the gate's record is about (`isAbout` and `sameCommand` of web/live.js), run in Node. Skipped where Node is not there."""
from __future__ import annotations

import json
import shutil
import subprocess
import unittest
from pathlib import Path

LIVE = Path(__file__).resolve().parents[1] / "engine" / "modules" / "task" / "web" / "live.js"
NODE = shutil.which("node")


@unittest.skipUnless(NODE, "Node is not installed")
class SameCommandTests(unittest.TestCase):
    def same(self, pairs: list) -> list:
        text = LIVE.read_text(encoding="utf-8")
        part = text[text.index("const flat = (text)"):text.index("function isHeld")]
        script = part + "\nconsole.log(JSON.stringify(" + json.dumps(pairs) + ".map(([row, target, cut]) => sameCommand(flat(row), flat(target), cut))));"
        done = subprocess.run([str(NODE), "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_calls_that_begin_alike_are_told_apart_by_their_end(self) -> None:
        call = "ado --conn ado stage-add --def payments-release --from DEV --var Server=one --name "
        self.assertEqual(self.same([[call + "IST", call + "IST", False], [call + "IST", call + "QAT", False], [call + "IST | head -5", call + "IST", False]]), [True, False, False])

    def test_a_row_the_record_cut_still_finds_its_call(self) -> None:
        """1.9.37: a refused call of 200 to 500 characters was drawn as a plain failure: the cut row has not the end of the command."""
        for size in (190, 201, 239, 300, 500, 900):
            command = ("ado --conn ado wiql " + "word and " * 120)[:size - 4] + " end"
            row = command if len(command) <= 200 else command[:199].rstrip() + "\u2026"
            target = command if len(command) <= 500 else command[:500].rstrip()
            rest = target.split(" ", 1)[1]  # the page shows the name of the program apart
            self.assertEqual(self.same([[row, target, len(command) > 500], [row, rest, len(command) > 500], [row, "git push origin main --force-with-lease now", False]]), [True, True, False], size)

    def test_with_an_id_the_text_does_not_count(self) -> None:
        text = LIVE.read_text(encoding="utf-8")
        part = text[text.index("const flat = (text)"):text.index("function isHeld")]
        call = {"id": "c2", "target": "git push origin main", "cut": False}
        entries = [{"command": "git push origin main", "ids": ["c1"]}, {"command": "another text", "ids": ["c1", "c2"]}, {"command": "git push origin main", "ids": []}, {"command": "git status -s", "ids": []}]
        done = subprocess.run([str(NODE), "-e", part + f"\nconsole.log(JSON.stringify({json.dumps(entries)}.map((one) => isAbout(one, {json.dumps(call)}))));"], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(json.loads(done.stdout or "null"), [False, True, True, False], done.stderr)


if __name__ == "__main__":
    unittest.main()
