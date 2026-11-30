"""Stage 2 of the hook extension: the command-hook file of older harness versions (`.github/hooks/harness.json`) is gone from the repository, and an install that still has it loses it when the board starts after an upgrade.
Only the harness's own file is removed; one the person changed stays, and is said."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict
from unittest import mock

import support  # noqa: F401 - the engine on sys.path
from support import REPO

import integrity
from core import oldhooks

ENTRY = {"type": "command", "exec": "python", "args": ["-S", ".harness/engine/launch.py"], "cwd": ".", "timeout": 600, "timeoutSec": 600}
OLDEST = {"type": "command", "bash": "python3 .harness/engine/hook.py", "powershell": "python .harness/engine/hook.py", "timeoutSec": 30}


def config(*entries: Dict[str, Any], event: str = "PreToolUse") -> str:
    return json.dumps({"version": 1, "hooks": {event: list(entries), "Stop": [dict(entries[0])]}}, indent=2)


class RetireTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self.root = Path(self._temporary.name)
        self.folder = self.root / ".github" / "hooks"
        self.folder.mkdir(parents=True)

    def put(self, text: str, name: str = "harness.json") -> Path:
        path = self.folder / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_the_repository_has_no_command_hook_file(self) -> None:
        self.assertFalse((REPO / ".github" / "hooks").exists())
        self.assertNotIn(".github/hooks/harness.json", json.loads((REPO / ".harness" / "registry.json").read_text(encoding="utf-8"))["engine"]["files"])

    def test_the_harnesss_own_file_in_any_version_is_removed_and_the_empty_folder_with_it(self) -> None:
        for text in (config(ENTRY), config(OLDEST), config(dict(ENTRY, matcher="^(?:Bash)$"))):
            path = self.put(text)
            self.assertEqual(oldhooks.found(self.root), (["harness.json"], []))
            self.assertEqual(oldhooks.retire(self.root), (["harness.json"], []))
            self.assertFalse(path.exists())
            self.assertFalse(self.folder.exists())
            self.folder.mkdir(parents=True)

    def test_a_file_the_person_changed_stays_and_is_named(self) -> None:
        for text in (config(ENTRY, dict(ENTRY, args=["-S", "mine.py"])), config(dict(ENTRY, extra=True)), config(dict(ENTRY, args=["-S", ".harness/engine/launch.py", "--mine"], note="x"))):
            path = self.put(text)
            self.assertEqual(oldhooks.retire(self.root), ([], ["harness.json"]))
            self.assertTrue(path.exists())
            path.unlink()

    def test_files_that_do_not_start_the_harness_are_left_alone_and_unsaid(self) -> None:
        other = self.put(config({"type": "command", "bash": "echo hi"}), "other.json")
        broken = self.put("{ not json", "broken.json")
        empty = self.put("{}", "empty.json")
        self.assertEqual(oldhooks.retire(self.root), ([], []))
        self.assertTrue(other.exists() and broken.exists() and empty.exists())

    def test_a_folder_with_another_file_keeps_it(self) -> None:
        self.put(config(ENTRY))
        mine = self.put("{}", "mine.json")
        oldhooks.retire(self.root)
        self.assertTrue(mine.exists())
        self.assertFalse((self.folder / "harness.json").exists())

    def test_no_folder_is_nothing_and_no_error(self) -> None:
        self.folder.rmdir()
        self.assertEqual(oldhooks.retire(self.root), ([], []))

    def test_a_file_that_cannot_be_removed_is_kept_and_said(self) -> None:
        self.put(config(ENTRY))
        with mock.patch.object(Path, "unlink", side_effect=PermissionError("no")):
            self.assertEqual(oldhooks.retire(self.root), ([], ["harness.json"]))


class StartTests(unittest.TestCase):
    """The first start of the board after an upgrade (`integrity.accept_on_start`) removes the file before it makes the list of guardrail files."""

    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self.root = Path(self._temporary.name)
        (self.root / ".harness").mkdir()
        (self.root / ".harness" / "registry.json").write_text(json.dumps({"version": "9.9.9"}), encoding="utf-8")
        (self.root / ".harness" / "engine").mkdir()
        (self.root / ".harness" / "engine" / "x.py").write_text("x = 1\n", encoding="utf-8")
        (self.root / ".github" / "hooks").mkdir(parents=True)
        self.path = self.root / ".github" / "hooks" / "harness.json"
        self.path.write_text(config(ENTRY), encoding="utf-8")
        patcher = mock.patch.dict("os.environ", {"HARNESS_INTEGRITY_DIR": str(self.root / "integrity-home")})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_an_upgrade_start_removes_the_old_file_says_so_and_lists_no_such_file(self) -> None:
        with mock.patch("sys.stderr") as said:
            self.assertEqual(integrity.accept_on_start(self.root), "made")
        self.assertFalse(self.path.exists())
        self.assertIn("removed the old hook file", "".join(str(call.args[0]) for call in said.write.call_args_list))
        self.assertEqual(integrity.problem(self.root), "")
        self.assertNotIn(".github/hooks/harness.json", (integrity.read(self.root) or {}).get("files", {}))

    def test_a_changed_file_stays_and_the_start_says_so(self) -> None:
        self.path.write_text(config(dict(ENTRY, extra=True)), encoding="utf-8")
        with mock.patch("sys.stderr") as said:
            integrity.accept_on_start(self.root)
        self.assertTrue(self.path.exists())
        self.assertIn("not removed", "".join(str(call.args[0]) for call in said.write.call_args_list))

    def test_a_start_of_the_same_version_removes_nothing(self) -> None:
        self.path.unlink()
        self.assertEqual(integrity.accept_on_start(self.root), "made")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(config(ENTRY), encoding="utf-8")
        integrity.accept_on_start(self.root)
        self.assertTrue(self.path.exists(), "a file that appears under the same version is a change nobody accepted, not an upgrade")


if __name__ == "__main__":
    unittest.main()
