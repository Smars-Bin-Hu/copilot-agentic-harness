"""Opens a folder of a task in the system's own file window: Finder on a Mac, File Explorer on Windows (`/api/folder`, the Files tab). It only looks: it works for a closed task and while the agent is at work.

The page names the task and a folder from the task folder; the full path is made here, by the same rule as a change of a file (`taskfileedit.place`): never outside the task, a hidden name or a link.
Only a folder is opened, never a file: opening a file could run it. On a Mac a folder with a dot in its name may be an app, so it is shown in the folder above it, not opened."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

from core import tasks

from . import taskfileedit
from .common import CommandError, say

APPS = {"darwin": "finder", "win32": "explorer"}  # the words of the page: `desk.files.open.<app>`


class NotOpened(CommandError):
    """The system did not open the folder. `folder`: its full path, for the page's Copy the path."""

    def __init__(self, message: str, folder: str) -> None:
        super().__init__(message)
        self.folder = folder


def app() -> str:
    """The file window this computer has: "finder", "explorer", or "" (the page then shows no button)."""
    return APPS.get(sys.platform, "")


def mac_command(folder: Path) -> List[str]:
    return ["/usr/bin/open", *(["-R"] if folder.suffix else []), str(folder)]


def launch(folder: Path) -> None:
    """OSError: it did not open. No time limit: `open` hands the folder to Finder and ends."""
    if sys.platform == "win32":
        os.startfile(str(folder) + os.sep)  # type: ignore[attr-defined]  # noqa: S606 - the separator at the end: only a folder, never `<name>.exe` beside it
        return
    if sys.platform != "darwin":
        raise OSError("no file window on this system")
    done = subprocess.run(mac_command(folder), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    if done.returncode:
        raise OSError(f"open ended with {done.returncode}")


def show(root: Path, task: str, relative: str) -> Dict[str, Any]:
    """Opens the folder `relative` of the task ("" = the task folder itself)."""
    folder = taskfileedit.place(root, task, relative) if relative else tasks.task_dir(root, task)
    if not folder.is_dir():
        raise CommandError(say("openfolder.refused.gone", path=relative.rstrip("/") + "/") if relative else say("openfolder.refused.task"))
    try:
        launch(folder)
    except OSError:
        raise NotOpened(say(f"openfolder.refused.{app() or 'none'}"), str(folder)) from None
    return {"path": relative}
