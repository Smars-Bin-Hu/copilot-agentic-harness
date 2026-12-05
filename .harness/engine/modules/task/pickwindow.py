"""The system's own window for choosing a folder or a zip file (the setup wizard and Settings use it: a browser cannot give the path of a folder).

The prompt is never part of a script: it travels in the environment (`HARNESS_PICK_PROMPT`, kept as it was)."""

from __future__ import annotations

import os
import subprocess
import sys
from typing import List, Optional

PICK_SECONDS = 300  # how long a person may look for the folder in the window of the system
PROMPT_VAR = "HARNESS_PICK_PROMPT"
MAC_PICK = ("on run argv", "activate", "POSIX path of (choose folder with prompt (item 1 of argv) default location (path to pictures folder))", "end run")
# The window asked for belongs to this one: on top and shown, though nothing can be seen of it. An owner that is never shown leaves the window behind the browser.
WINDOWS_OWNER = (
    "[Console]::OutputEncoding = [Text.Encoding]::UTF8; Add-Type -AssemblyName System.Windows.Forms; "
    "$owner = New-Object System.Windows.Forms.Form -Property @{TopMost = $true; ShowInTaskbar = $false; Opacity = 0; FormBorderStyle = 'None'}; "
    "$owner.Show(); $owner.Activate(); "
)
WINDOWS_PICK = (
    WINDOWS_OWNER +
    "$box = New-Object System.Windows.Forms.FolderBrowserDialog; $box.Description = $env:" + PROMPT_VAR + "; "
    "if ($box.ShowDialog($owner) -eq [System.Windows.Forms.DialogResult]::OK) { $box.SelectedPath }"
)
MAC_FILE = ("on run argv", "activate", 'POSIX path of (choose file with prompt (item 1 of argv) of type {"zip"})', "end run")
WINDOWS_FILE = (
    WINDOWS_OWNER +
    "$box = New-Object System.Windows.Forms.OpenFileDialog; $box.Filter = 'zip|*.zip'; $box.Title = $env:" + PROMPT_VAR + "; "
    "if ($box.ShowDialog($owner) -eq [System.Windows.Forms.DialogResult]::OK) { $box.FileName }"
)


def picker(prompt: str) -> Optional[List[str]]:
    """The command that opens the system's window for choosing a folder, or None where there is none (a browser cannot give the path of a folder). The prompt is never part of a script."""
    if sys.platform == "darwin":
        return ["osascript", *[part for line in MAC_PICK for part in ("-e", line)], prompt]
    if sys.platform == "win32":
        return ["powershell", "-NoProfile", "-NonInteractive", "-STA", "-Command", WINDOWS_PICK]
    return None


def file_picker(prompt: str) -> Optional[List[str]]:
    """The same window for one zip file (Settings)."""
    if sys.platform == "darwin":
        return ["osascript", *[part for line in MAC_FILE for part in ("-e", line)], prompt]
    if sys.platform == "win32":
        return ["powershell", "-NoProfile", "-NonInteractive", "-STA", "-Command", WINDOWS_FILE]
    return None


def pick(prompt: str, timeout: float = PICK_SECONDS, file: bool = False) -> str:
    """Opens that window and waits for the person: the folder they chose, or "" when they cancelled or took too long. OSError: the window could not be opened, so the path is typed."""
    command = file_picker(prompt) if file else picker(prompt)
    if command is None:
        raise OSError("no folder window on this system")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    try:
        done = subprocess.run(command, capture_output=True, timeout=timeout, env={**os.environ, PROMPT_VAR: prompt}, creationflags=flags)
    except subprocess.TimeoutExpired:
        return ""
    if done.returncode == 0:
        return done.stdout.decode("utf-8", "replace").strip()
    if b"(-128)" in done.stderr:  # Cancel on a Mac; on Windows it is an empty answer
        return ""
    raise OSError(done.stderr.decode("utf-8", "replace").strip()[:300])
