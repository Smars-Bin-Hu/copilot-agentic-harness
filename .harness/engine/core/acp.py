"""A small client for the Agent Client Protocol of Copilot CLI (`copilot --acp`, 1.10). Python standard library only.

The board starts one `copilot --acp` process (`acpbridge` makes it look like an agent host to the board). The wire is newline-delimited JSON-RPC 2.0 on the process's stdin and stdout.
What is here comes from the spikes of 2026-12-06 (Copilot CLI 1.0.121, `.local/loops/2026-12-06-cli-backend/spike/RESULTS.md`).

Rules this module keeps:
- The command always carries `--allow-tool=extension-permission-access(project:harness)`: without it the harness extension asks to be launched, and a chat with no extension has no gate.
  `GITHUB_COPILOT_PROMPT_MODE_EXTENSIONS` is for `copilot -p` only; it is set anyway (it changes nothing in ACP).
- The API key is never read here: only the path of the providers file goes in the environment (`COPILOT_PROVIDERS_CONFIG`).
- The process runs in its own process group and its whole tree ends with the board (`procrun.end_tree`).
- One thread reads stdout. A request of the agent (`session/request_permission`, `elicitation/create`) goes to `on_message` like a notification; the caller answers it with `respond`.
"""

from __future__ import annotations

import collections
import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

from . import pace, procrun

PROTOCOL = 1
MIN_VERSION = (1, 0, 121)  # the version the spikes ran on: older ones were not checked
CLI_ENV = "HARNESS_COPILOT_CLI"  # a person may point at the `copilot` command by hand; `off` switches the CLI way off
PROVIDERS_ENV = "HARNESS_COPILOT_PROVIDERS"  # the providers file (BYOK); default `~/.config/harness-byok/providers.json`
DEFAULT_PROVIDERS = "~/.config/harness-byok/providers.json"
EXTENSION_FLAG = "--allow-tool=extension-permission-access(project:harness)"
CALL_TIMEOUT = 60.0
VERSION_TIMEOUT = 25.0
GROWS = ("initialize", "session/new", "session/load", "session/list")  # calls that start or read something: their limit grows on a slow computer. A setting is not among them: it is asked while the link is held, and a Stop would wait behind it
LINES_KEPT = 200  # lines of stderr kept for a failure's reason
LINE_MAX = 64 * 1024 * 1024  # a line longer than this is dropped (a broken process must not fill the memory)
STOP_GRACE = 3.0


class AcpError(Exception):
    """The agent answered with an error, or the exchange broke. `code` is the JSON-RPC error code (0 when there is none)."""

    def __init__(self, message: str, code: int = 0) -> None:
        super().__init__(message)
        self.code = code


class Closed(AcpError):
    """The process ended or its pipes closed."""


def switched_off(environ: Optional[Dict[str, str]] = None) -> bool:
    return str((os.environ if environ is None else environ).get(CLI_ENV, "")).strip().lower() == "off"


def standard_places(environ: Optional[Dict[str, str]] = None) -> List[str]:
    env = os.environ if environ is None else environ
    home = env.get("HOME") or env.get("USERPROFILE") or ""
    places = ["/opt/homebrew/bin/copilot", "/usr/local/bin/copilot"]
    if home:
        places += [os.path.join(home, ".npm-global", "bin", "copilot"), os.path.join(home, ".local", "bin", "copilot")]
    appdata = env.get("APPDATA")
    if appdata:
        places.append(os.path.join(appdata, "npm", "copilot.cmd"))
    return places


def find_copilot(environ: Optional[Dict[str, str]] = None, folders: Optional[List[str]] = None, exists: Callable[[str], bool] = os.path.isfile) -> Optional[str]:
    """The `copilot` command: `HARNESS_COPILOT_CLI`, else the folders given (tool folders first), the PATH, then the usual places. None when it is not there or switched off."""
    env = os.environ if environ is None else environ
    if switched_off(env):
        return None
    given = str(env.get(CLI_ENV, "")).strip()
    if given:
        return given if exists(given) else None
    for folder in folders or []:
        for name in ("copilot", "copilot.cmd", "copilot.exe"):
            candidate = os.path.join(folder, name)
            if exists(candidate):
                return candidate
    found = shutil.which("copilot", path=env.get("PATH"))
    if found:
        return found
    return next((place for place in standard_places(env) if exists(place)), None)


def parse_version(text: str) -> Optional[Tuple[int, int, int]]:
    found = re.search(r"(\d+)\.(\d+)\.(\d+)", str(text or ""))
    return (int(found.group(1)), int(found.group(2)), int(found.group(3))) if found else None


def version_of(command: str, run: Callable[..., Any] = procrun.run) -> str:
    """`copilot --version` as `1.0.121`, or "" when it does not answer."""
    try:
        done = run([command, "--version"], timeout=pace.scaled(VERSION_TIMEOUT), capture_output=True, text=True)
    except (OSError, subprocess.SubprocessError):
        return ""
    found = parse_version((getattr(done, "stdout", "") or "") + " " + (getattr(done, "stderr", "") or ""))
    return ".".join(str(part) for part in found) if found else ""


def too_old(version: str) -> bool:
    found = parse_version(version)
    return found is None or found < MIN_VERSION


def providers_path(environ: Optional[Dict[str, str]] = None) -> Path:
    env = os.environ if environ is None else environ
    return Path(os.path.expanduser(str(env.get(PROVIDERS_ENV) or DEFAULT_PROVIDERS)))


def providers_state(path: Path) -> Dict[str, Any]:
    """Whether the providers file is there and only its owner can read it. The file is never opened."""
    try:
        info = path.stat()
    except OSError:
        return {"path": str(path), "found": False, "private": False}
    private = os.name == "nt" or not (info.st_mode & 0o077)
    return {"path": str(path), "found": True, "private": private}


def command(program: str) -> List[str]:
    return [program, "--acp", "--experimental", EXTENSION_FLAG]


def child_env(base: Dict[str, str], home: Path, providers: Optional[Path]) -> Dict[str, str]:
    """The environment of the process: the board's (with its tool folders, identities and mark), Copilot's home for the board, and the path of the providers file when it is there."""
    env = dict(base)
    env["COPILOT_HOME"] = str(home)
    env["GITHUB_COPILOT_PROMPT_MODE_EXTENSIONS"] = "true"
    if providers is not None:
        env["COPILOT_PROVIDERS_CONFIG"] = str(providers)
    else:
        env.pop("COPILOT_PROVIDERS_CONFIG", None)
    return env


class Agent:
    """One `copilot --acp` process. `on_message(message)` gets every notification and every request of the agent, on the reader thread (it must not block long)."""

    def __init__(self, argv: List[str], cwd: str, env: Dict[str, str], on_message: Callable[[Dict[str, Any]], None],
                 popen: Callable[..., Any] = subprocess.Popen) -> None:
        self.argv, self.cwd, self.env, self.on_message, self._popen = argv, cwd, env, on_message, popen
        self.process: Any = None
        self.pid: Optional[int] = None
        self.closed = False
        self.counter = 0
        self.lines: Deque[str] = collections.deque(maxlen=LINES_KEPT)
        self._state = threading.Condition()
        self._write = threading.Lock()
        self._waiting: Dict[int, Dict[str, Any]] = {}
        self.started_at = 0.0

    def start(self) -> None:
        popen: Dict[str, Any] = {"stdin": subprocess.PIPE, "stdout": subprocess.PIPE, "stderr": subprocess.PIPE, "cwd": self.cwd, "env": self.env}
        if os.name == "nt":
            popen["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            popen["start_new_session"] = True
        try:
            self.process = self._popen(self.argv, **popen)
        except (OSError, subprocess.SubprocessError) as error:
            raise Closed(f"cannot start copilot: {type(error).__name__}") from None
        self.pid = getattr(self.process, "pid", None)
        self.started_at = time.monotonic()
        threading.Thread(target=self._read, name="acp-reader", daemon=True).start()
        threading.Thread(target=self._errors, name="acp-stderr", daemon=True).start()

    def alive(self) -> bool:
        return not self.closed and self.process is not None and self.process.poll() is None

    def _errors(self) -> None:
        try:
            for raw in iter(self.process.stderr.readline, b""):
                line = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
                if line.strip():
                    self.lines.append(line.rstrip()[:500])
        except (OSError, ValueError, AttributeError):
            pass

    def _read(self) -> None:
        try:
            for raw in iter(self.process.stdout.readline, b""):
                if len(raw) > LINE_MAX:
                    continue
                try:
                    message = json.loads(raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw)
                except ValueError:
                    continue
                if isinstance(message, dict):
                    self._route(message)
        except (OSError, ValueError, AttributeError):
            pass
        finally:
            self._ended()

    def _route(self, message: Dict[str, Any]) -> None:
        if "id" in message and "method" not in message:
            with self._state:
                entry = self._waiting.pop(message["id"], None) if isinstance(message.get("id"), int) else None
                if entry is None:
                    return
                entry["message"] = message
                entry["event"].set()
            return
        try:
            self.on_message(message)
        except Exception:  # noqa: BLE001 - a fault of the handler must not end the reader
            if "id" in message and "method" in message:
                self.respond(message["id"], error={"code": -32603, "message": "the board could not handle the request"})

    def _ended(self) -> None:
        with self._state:
            self.closed = True
            for entry in self._waiting.values():
                entry["error"] = Closed("copilot ended while the call waited")
                entry["event"].set()
            self._waiting.clear()
            self._state.notify_all()
        try:
            self.on_message({"method": "_closed", "params": {"lines": list(self.lines)[-5:]}})
        except Exception:  # noqa: BLE001
            pass

    def _send(self, message: Dict[str, Any]) -> None:
        data = (json.dumps(message) + "\n").encode("utf-8")
        with self._write:
            if self.closed or self.process is None:
                raise Closed("closed")
            try:
                self.process.stdin.write(data)
                self.process.stdin.flush()
            except (OSError, ValueError, AttributeError):
                raise Closed("the pipe to copilot broke") from None

    def call(self, method: str, params: Optional[Dict[str, Any]] = None, timeout: Optional[float] = CALL_TIMEOUT) -> Any:
        """Ask and wait for the answer (None: no limit). Raises AcpError with the agent's own message, or Closed."""
        entry: Dict[str, Any] = {"event": threading.Event(), "message": None, "error": None}
        with self._state:
            if self.closed:
                raise Closed("closed")
            self.counter += 1
            mine = self.counter
            self._waiting[mine] = entry
        try:
            self._send({"jsonrpc": "2.0", "id": mine, "method": method, "params": params or {}})
        except Closed:
            with self._state:
                self._waiting.pop(mine, None)
            raise
        if timeout is not None and method in GROWS:
            timeout = pace.scaled(timeout)
        if not entry["event"].wait(timeout):
            with self._state:
                self._waiting.pop(mine, None)
            raise AcpError(f"{method}: no answer in {timeout:g} s")
        if entry["error"] is not None:
            raise entry["error"]
        message = entry["message"] or {}
        if "error" in message:
            error = message["error"] if isinstance(message["error"], dict) else {}
            raise AcpError(f"{method} failed: {str(error.get('message') or message['error'])[:500]}", int(error.get("code") or 0) if isinstance(error.get("code"), int) else 0)
        return message.get("result")

    def call_async(self, method: str, params: Optional[Dict[str, Any]], done: Callable[[Any, Optional[AcpError]], None]) -> None:
        """Ask without waiting: `done(result, error)` runs on a thread of its own when the answer comes (a prompt lasts as long as its turn)."""
        def wait() -> None:
            try:
                result = self.call(method, params, timeout=None)
            except AcpError as error:
                done(None, error)
                return
            done(result, None)
        threading.Thread(target=wait, name="acp-" + method.replace("/", "-"), daemon=True).start()

    def notify(self, method: str, params: Optional[Dict[str, Any]] = None) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params or {}})

    def respond(self, ident: Any, result: Any = None, error: Optional[Dict[str, Any]] = None) -> None:
        message: Dict[str, Any] = {"jsonrpc": "2.0", "id": ident}
        if error is not None:
            message["error"] = error
        else:
            message["result"] = result if result is not None else {}
        self._send(message)

    def initialize(self, elicitation: bool = True) -> Dict[str, Any]:
        capabilities: Dict[str, Any] = {"elicitation": {"form": {}}} if elicitation else {}
        return self.call("initialize", {"protocolVersion": PROTOCOL, "clientCapabilities": capabilities, "clientInfo": {"name": "harness-board", "version": "1"}}) or {}

    def close(self) -> None:
        """End the process and every process it started. Never raises."""
        with self._state:
            already = self.closed
            self.closed = True
        if self.process is None:
            return
        try:
            self.process.stdin.close()
        except (OSError, ValueError, AttributeError):
            pass
        if not already:
            deadline = time.monotonic() + STOP_GRACE
            while time.monotonic() < deadline and self.process.poll() is None:
                time.sleep(0.05)
        if self.process.poll() is None:
            procrun.end_tree(self.process)
        for pipe in (self.process.stdout, self.process.stderr):
            try:
                pipe.close()
            except (OSError, ValueError, AttributeError):
                pass
