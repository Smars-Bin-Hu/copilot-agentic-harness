"""The board in a window of its own (1.9.29): `open(url)` stands where `webbrowser.open` stood. It starts Chrome or Edge in app mode (`--app=<url>`): a window with no address bar and no tab strip,
named and drawn after the page. No such browser, or `board_window: tab` in `user.override.json`: the default browser gets a tab, as before.

1.9.30 (the person): Chrome first on Windows too. A start that fails opens no tab: `open` says False and the board tells the person. Whether the window came is known by the board alone (the page
pairs); what this module adds is the sure failure: `failed()` gives the exit code of a browser that ended with an error, at any time after its start. An end with 0 says nothing (`open` on macOS,
or a browser that handed the address to the one that runs).

The browser keeps its own profile (no `--user-data-dir`): a link the page opens in a new window lands in the person's browser, paired. On macOS the browser is started through `open -na <bundle>`, so it is
not a child of the board and does not get the board's environment; on Windows the program is started detached. Linux always gets the tab. The address is one argument of a list, never part of a command
line that a shell splits (the paths hold spaces: "Google Chrome.app"). `BROWSER` is not read here; `webbrowser` reads it for the tab. Stdlib only.
"""

from __future__ import annotations

import os
import subprocess
import sys
import webbrowser
from pathlib import Path
from typing import Any, Callable, List, Optional

from core import config

USER = "user"
KEY = "board_window"
APP, TAB = "app", "tab"
SOON = 1.0  # seconds `start` waits for an error that comes at once; a later one is found by `failed()`
VALUES = (APP, TAB)
MAC = {"chrome": "Google Chrome.app", "edge": "Microsoft Edge.app"}
WINDOWS = {"edge": ("Microsoft", "Edge", "Application", "msedge.exe"), "chrome": ("Google", "Chrome", "Application", "chrome.exe")}
WINDOWS_ROOTS = ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")  # where the installers of both put them
ORDER = {"darwin": ("chrome", "edge"), "win32": ("chrome", "edge")}  # 1.9.30 (the person): Chrome first on both
STARTED: List[Any] = []  # the browser process of the last start (one at most)


def wanted(root: Optional[Path]) -> str:
    """`app` or `tab`: what the person set (`board_window` of the user policy). Anything but `tab` is `app`; a policy that cannot be read too."""
    if root is None:
        return APP
    try:
        found = config.policy_or_empty(root, USER).get(KEY)
    except Exception:  # noqa: BLE001 - opening the page never fails on a setting
        return APP
    return TAB if found == TAB else APP


def invalid(root: Optional[Path]) -> Optional[str]:
    """The value of `board_window` when it is neither `app` nor `tab` (it then counts as `app`), as text; None when it is valid, not set, or the policy cannot be read. For `doctor`."""
    if root is None:
        return None
    try:
        found = config.policy_or_empty(root, USER).get(KEY)
    except Exception:  # noqa: BLE001
        return None
    return None if found is None or (isinstance(found, str) and found in VALUES) else repr(found)


def browser(platform: Optional[str] = None, environ: Optional[Any] = None, home: Optional[Path] = None) -> Optional[Path]:
    """The browser that can open an app window on this computer: an `.app` bundle on macOS, an `.exe` on Windows. None: there is none (or this is Linux)."""
    platform = sys.platform if platform is None else platform
    environ = os.environ if environ is None else environ
    for name in ORDER.get(platform, ()):
        if platform == "darwin":
            places = [Path("/Applications") / MAC[name], (home or Path.home()) / "Applications" / MAC[name]]
        else:
            places = [Path(environ[key]).joinpath(*WINDOWS[name]) for key in WINDOWS_ROOTS if environ.get(key)]
        for place in places:
            try:
                if place.exists():
                    return place
            except OSError:
                continue
    return None


def command(program: Path, url: str, platform: Optional[str] = None) -> List[str]:
    """The words that start `program` with `url` in an app window. Each is one argument."""
    platform = sys.platform if platform is None else platform
    if platform == "darwin":
        return ["open", "-na", str(program), "--args", f"--app={url}"]
    return [str(program), f"--app={url}"]


def start(words: List[str], platform: Optional[str] = None) -> bool:
    """Start the browser and do not wait for it. False: it could not be started, or it ended with an error at once."""
    platform = sys.platform if platform is None else platform
    more: dict = {}
    if platform == "win32":
        more["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        more["start_new_session"] = True
    del STARTED[:]
    try:
        process = subprocess.Popen(words, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, **more)
    except (OSError, ValueError):
        return False
    STARTED.append(process)
    try:
        return process.wait(timeout=SOON) == 0  # `open`, or a browser that handed the address to the one that runs, ends at once with 0
    except subprocess.TimeoutExpired:
        return True  # the browser itself: it runs on; `failed()` tells a later error


def failed() -> Optional[int]:
    """The exit code of the browser of the last start when it ended with an error; None while it runs, after an end with 0, and with no start. Never raises."""
    try:
        code = STARTED[-1].poll() if STARTED else None
    except Exception:  # noqa: BLE001
        return None
    return code if code else None


def open(url: str, root: Optional[Path] = None, tab: Optional[Callable[[str], Any]] = None, starter: Optional[Callable[[List[str]], bool]] = None,  # noqa: A001 - named as `webbrowser.open`
         finder: Optional[Callable[[], Optional[Path]]] = None) -> bool:
    """Open `url` in an app window; with no browser for one (or `board_window: tab`), in a tab of the default browser. Whether it was started: a browser that is there and does not start
    gets no tab (1.9.30: the board says that the window did not open). Never raises. `tab`, `starter` and `finder` exist for the tests."""
    if wanted(root) == APP:
        try:
            program = (finder or browser)()
        except Exception:  # noqa: BLE001 - as no browser
            program = None
        if program is not None:
            try:
                return bool((starter or start)(command(program, url)))
            except Exception:  # noqa: BLE001
                return False
    try:
        return bool((tab or webbrowser.open)(url))
    except Exception:  # noqa: BLE001 - the caller tells the person to pair by hand
        return False


def open_tab(url: str) -> bool:
    """A tab of the default browser, whatever the setting says: the page of a browser that asks to be paired gets its own browser. Never raises."""
    try:
        return bool(webbrowser.open(url))
    except Exception:  # noqa: BLE001
        return False


def opener(root: Optional[Path]) -> Callable[[str], bool]:
    """`open` for the board of the copy at `root`: one argument, as `webbrowser.open`."""
    return lambda url: open(url, root)
