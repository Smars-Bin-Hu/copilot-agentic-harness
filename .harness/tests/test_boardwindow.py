"""1.9.29: the board opens in a window of its own (Edge or Chrome in app mode), and falls back to a tab of the default browser."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, List, Optional
from unittest import mock

import support  # noqa: F401 - the test environment
from taskcase import TaskCase

from modules.task import boardserve, boardwindow

URL = "http://127.0.0.1:8765/#pair=abc"


class FindTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)

    def windows(self, *programs: str) -> dict:
        """A Windows machine with these programs (`edge`, `chrome`, `chrome-local`): the environment that names its folders."""
        environ = {"ProgramFiles(x86)": str(self.base / "Program Files (x86)"), "ProgramFiles": str(self.base / "Program Files"), "LOCALAPPDATA": str(self.base / "Local")}
        for name in programs:
            home = environ["LOCALAPPDATA" if name.endswith("-local") else "ProgramFiles(x86)" if name == "edge" else "ProgramFiles"]
            place = Path(home).joinpath(*boardwindow.WINDOWS[name.split("-")[0]])
            place.parent.mkdir(parents=True, exist_ok=True)
            place.write_bytes(b"")
        return environ

    def test_windows_takes_edge_before_chrome(self) -> None:
        found = boardwindow.browser("win32", self.windows("chrome", "edge"))
        self.assertEqual(found.name, "msedge.exe")

    def test_windows_takes_chrome_when_there_is_no_edge_also_from_the_users_own_folder(self) -> None:
        self.assertIn("Local", str(boardwindow.browser("win32", self.windows("chrome-local"))))
        self.assertIn("Program Files", str(boardwindow.browser("win32", self.windows("chrome"))))  # the machine's own comes first

    def test_windows_with_neither_and_with_no_folder_names_finds_none(self) -> None:
        self.assertIsNone(boardwindow.browser("win32", self.windows()))
        self.assertIsNone(boardwindow.browser("win32", {}))

    def test_mac_takes_chrome_before_edge_and_looks_in_the_users_applications_too(self) -> None:
        home = self.base / "home"
        (home / "Applications" / "Microsoft Edge.app").mkdir(parents=True)
        with mock.patch.object(Path, "exists", lambda path: str(path).startswith(str(home)) and Path.is_dir(path)):  # nothing in /Applications
            self.assertEqual(boardwindow.browser("darwin", {}, home).name, "Microsoft Edge.app")
            (home / "Applications" / "Google Chrome.app").mkdir()
            self.assertEqual(boardwindow.browser("darwin", {}, home).name, "Google Chrome.app")

    def test_linux_finds_none(self) -> None:
        self.assertIsNone(boardwindow.browser("linux", self.windows("edge")))


class CommandTests(unittest.TestCase):
    def test_a_path_with_spaces_and_the_address_stay_one_argument_each(self) -> None:
        mac = boardwindow.command(Path("/Applications/Google Chrome.app"), URL, "darwin")
        self.assertEqual(mac, ["open", "-na", "/Applications/Google Chrome.app", "--args", f"--app={URL}"])
        program = Path("C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe")
        self.assertEqual(boardwindow.command(program, URL, "win32"), [str(program), f"--app={URL}"])

    def test_start_tells_a_program_that_is_not_there_and_one_that_ends_with_an_error(self) -> None:
        self.assertFalse(boardwindow.start(["/no/such/program", "x"]))
        self.assertFalse(boardwindow.start([sys.executable, "-c", "raise SystemExit(3)"]))
        self.assertTrue(boardwindow.start([sys.executable, "-c", "pass"]))

    def test_start_does_not_wait_for_a_program_that_runs_on(self) -> None:
        with mock.patch.object(boardwindow, "SOON", 0.2):
            made: List[Any] = []
            real = subprocess.Popen
            with mock.patch.object(subprocess, "Popen", lambda *args, **more: made.append(real(*args, **more)) or made[-1]):
                self.assertTrue(boardwindow.start([sys.executable, "-c", "import time; time.sleep(30)"]))
            self.addCleanup(made[0].wait)
            self.addCleanup(made[0].kill)
            self.assertIsNone(made[0].poll())


class OpenTests(TaskCase):
    def setting(self, value: Any) -> None:
        (self.root / ".harness" / "policies" / "user.override.json").write_text(json.dumps({boardwindow.KEY: value}), encoding="utf-8")

    def opened(self, program: Optional[Path] = Path("/Applications/Google Chrome.app"), starts: Any = True, tab: Any = True) -> tuple:
        started: List[List[str]] = []
        tabs: List[str] = []

        def starter(words: List[str]) -> bool:
            started.append(words)
            if isinstance(starts, Exception):
                raise starts
            return starts

        def to_tab(url: str) -> bool:
            tabs.append(url)
            if isinstance(tab, Exception):
                raise tab
            return tab

        return boardwindow.open(URL, self.root, tab=to_tab, starter=starter, finder=lambda: program), started, tabs

    def test_the_shipped_setting_opens_an_app_window_and_no_tab(self) -> None:
        done, started, tabs = self.opened()
        self.assertTrue(done)
        self.assertEqual(started, [boardwindow.command(Path("/Applications/Google Chrome.app"), URL)])
        self.assertEqual(tabs, [])

    def test_no_browser_a_failed_start_and_a_start_that_raises_open_the_tab(self) -> None:
        for name, more in (("none", {"program": None}), ("failed", {"starts": False}), ("raised", {"starts": OSError("refused")})):
            with self.subTest(name):
                done, _started, tabs = self.opened(**more)
                self.assertTrue(done)
                self.assertEqual(tabs, [URL])

    def test_the_setting_tab_opens_the_tab_and_any_other_value_the_app_window(self) -> None:
        self.setting("tab")
        _done, started, tabs = self.opened()
        self.assertEqual((started, tabs), ([], [URL]))
        for value in ("app", "window", "", 3, None, ["tab"]):
            with self.subTest(value=value):
                self.setting(value)
                _done, started, tabs = self.opened()
                self.assertEqual((len(started), tabs), (1, []))

    def test_a_broken_override_file_is_the_app_window(self) -> None:
        (self.root / ".harness" / "policies" / "user.override.json").write_text("{not json", encoding="utf-8")
        self.assertEqual(boardwindow.wanted(self.root), "app")

    def test_nothing_opens_says_false_and_never_raises(self) -> None:
        self.assertFalse(self.opened(program=None, tab=False)[0])
        self.assertFalse(self.opened(program=None, tab=RuntimeError("no browser"))[0])

    def test_the_board_opens_its_page_through_it(self) -> None:
        self.new()
        board = boardserve.Board(self.root, True, 8765, [], None, 3)
        with mock.patch.object(boardwindow, "browser", lambda: Path("/Applications/Google Chrome.app")), mock.patch.object(boardwindow, "start", return_value=True) as start, \
                mock.patch.object(boardwindow.webbrowser, "open") as tab:
            self.assertTrue(board.open_page())
        words = start.call_args[0][0]
        self.assertTrue(words[-1].startswith("--app=http://127.0.0.1:8765/"))
        self.assertIn("#pair=", words[-1])
        tab.assert_not_called()

    def test_a_start_with_no_opener_of_its_own_uses_it_too(self) -> None:
        """`serve` with no `opener` (what `task board` runs): a second start that cannot reach the running board opens the address through `boardwindow`."""
        self.new()
        seen: List[Any] = []
        with mock.patch.object(boardserve, "running_board", return_value=8765), mock.patch.object(boardserve, "open_again", return_value=False), \
                mock.patch.object(boardwindow, "opener", lambda root: lambda url: seen.append((root, url)) or True):
            found = boardserve.serve(self.root, interactive=True, out=io.StringIO())
        self.assertTrue(found["already"])
        self.assertEqual(seen, [(self.root, "http://127.0.0.1:8765/")])


if __name__ == "__main__":
    unittest.main()
