"""The Windows calls for network drives, in one place (Windows server pack). Python's own ctypes on mpr.dll, no package, no `net use`.

  letters()   every drive letter of this logon session that names a shared folder (`WNetGetConnectionW`): `{"Y:": {"remote", "connected"}}`. Local calls only.
  user(name)  the account a connection uses (`WNetGetUserW`).
  connect()   connect a letter (or no letter: a test) to a shared folder with an account and a password (`WNetAddConnection2W`), in a thread with a time limit:
              a server that does not answer never holds the caller. The password goes to Windows and nowhere else.
  cancel()    take a connection away again (`WNetCancelConnection2W`); never by force: with a file open on it Windows refuses. `forget`: Windows does not bring it back at the next sign-in.
  look()      open a connected folder once, as a look into it does, with a time limit: an account may be let in and still not see the folder.
  free()      the letters nothing uses on this computer.
  apart()     run a command in a logon session of its own that reaches other computers with another account (`core.netonly`): a test of an account while the person's own session holds another one (1219).

Windows keeps drive letters per logon session. One server takes one account per session (error 1219). A drive may point below a share (`\\\\srv\\e$\\Feeds`).

`backend()` gives the real calls on Windows; a fake when `HARNESS_LAB_DRIVES` names a JSON file (the tests and the lab board on a Mac); else None (no drives here).
The fake keeps its state in that file, so a hook, the CLI and the board share it.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

LAB_SESSION = "HARNESS_LAB_DRIVES_SESSION"  # the lab: this process stands for a logon session of its own, `[account, password]` as JSON (`FakeNet.apart`)
LAB = "HARNESS_LAB_DRIVES"  # a JSON file of fake drives and servers (tests, the lab board); never set on a person's computer
TIMEOUT = -1  # what `connect` answers when Windows did not answer within the time limit

OK = 0
ACCESS_DENIED = 5
BAD_NETPATH = 53
BAD_NET_NAME = 67
ALREADY_ASSIGNED = 85
INVALID_PASSWORD = 86
SEM_TIMEOUT = 121
CONNECTION_UNAVAIL = 1201
ALREADY_REMEMBERED = 1202
NO_NET_OR_BAD_PATH = 1203
CREDENTIAL_CONFLICT = 1219
NO_NETWORK = 1222
CONNECTION_REFUSED = 1225
NETWORK_UNREACHABLE = 1231
LOGON_FAILURE = 1326
ACCOUNT_RESTRICTION = 1327
PASSWORD_EXPIRED = 1330
ACCOUNT_DISABLED = 1331
ACCOUNT_LOCKED = 1909
NOT_CONNECTED = 2250
OPEN_FILES = 2401
DEVICE_IN_USE = 2404

REFUSED = frozenset((INVALID_PASSWORD, LOGON_FAILURE, ACCOUNT_RESTRICTION, PASSWORD_EXPIRED, ACCOUNT_DISABLED, ACCOUNT_LOCKED))  # the account or its password was refused: never tried again by itself
DOWN = frozenset((TIMEOUT, BAD_NETPATH, BAD_NET_NAME, SEM_TIMEOUT, NO_NET_OR_BAD_PATH, NO_NETWORK, CONNECTION_REFUSED, NETWORK_UNREACHABLE, 59, 64))
TAKEN = frozenset((ALREADY_ASSIGNED, ALREADY_REMEMBERED))


LETTERS = tuple(chr(code) + ":" for code in range(ord("Z"), ord("C"), -1))  # offered for a new drive, from Z: down; never A:, B:, C:


def word(code: int) -> str:
    """One word for an answer: ok, denied, other-account, taken, down, noaccess, busy, failed."""
    if code == OK:
        return "ok"
    if code in REFUSED:
        return "denied"
    if code == CREDENTIAL_CONFLICT:
        return "other-account"
    if code in TAKEN:
        return "taken"
    if code in DOWN:
        return "down"
    if code == ACCESS_DENIED:
        return "noaccess"
    if code in (OPEN_FILES, DEVICE_IN_USE):
        return "busy"
    return "failed"


def letter_of(name: str) -> str:
    """`y`, `Y:`, `y:\\` -> `Y:`; "" when it is no drive letter."""
    found = re.match(r"^\s*([A-Za-z]):?[\\/]?\s*$", str(name or ""))
    return found.group(1).upper() + ":" if found else ""


def unc(path: str) -> str:
    """A shared folder written either way (`//srv/e$/Feeds/`, `\\\\SRV\\e$\\Feeds`) as Windows writes it, with no slash at the end: `\\\\srv\\e$\\Feeds`. Case is kept."""
    text = str(path or "").strip().replace("/", "\\")
    if not text.startswith("\\\\"):
        return ""
    parts = [part for part in text[2:].split("\\") if part]
    return "\\\\" + "\\".join(parts) if len(parts) >= 2 else ""


def server_of(remote: str) -> str:
    parts = [part for part in str(remote or "").replace("/", "\\").split("\\") if part]
    return parts[0].lower() if parts else ""


def _with_limit(run: Callable[[], int], seconds: float) -> int:
    """`run()` in a thread; TIMEOUT when it did not end in time (the thread is left to end by itself: nothing waits for it)."""
    box: List[int] = []

    def go() -> None:
        try:
            box.append(int(run()))
        except Exception:  # noqa: BLE001 - an answer that cannot be read is a failure
            box.append(-2)

    thread = threading.Thread(target=go, name="harness-drive", daemon=True)
    thread.start()
    thread.join(max(0.1, seconds))
    return box[0] if box else TIMEOUT


# --- the real calls ---------------------------------------------------------------------------------------------------------------------------------------------

class WinNet:
    """mpr.dll through ctypes. Windows only."""

    RESOURCETYPE_DISK = 1
    CONNECT_UPDATE_PROFILE = 1
    CONNECT_TEMPORARY = 4

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        self.ctypes, self.wintypes = ctypes, wintypes
        self.mpr = ctypes.WinDLL("mpr", use_last_error=True)  # type: ignore[attr-defined]

        class NetResource(ctypes.Structure):
            _fields_ = [("dwScope", wintypes.DWORD), ("dwType", wintypes.DWORD), ("dwDisplayType", wintypes.DWORD), ("dwUsage", wintypes.DWORD),
                        ("lpLocalName", wintypes.LPWSTR), ("lpRemoteName", wintypes.LPWSTR), ("lpComment", wintypes.LPWSTR), ("lpProvider", wintypes.LPWSTR)]

        self.NetResource = NetResource
        self.mpr.WNetAddConnection2W.argtypes = [ctypes.POINTER(NetResource), wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
        self.mpr.WNetAddConnection2W.restype = wintypes.DWORD
        self.mpr.WNetCancelConnection2W.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.BOOL]
        self.mpr.WNetCancelConnection2W.restype = wintypes.DWORD
        self.mpr.WNetGetConnectionW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        self.mpr.WNetGetConnectionW.restype = wintypes.DWORD
        self.mpr.WNetGetUserW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        self.mpr.WNetGetUserW.restype = wintypes.DWORD

    def remote(self, letter: str) -> Tuple[str, bool]:
        """Where a letter points, and whether it is connected now (a remembered drive that is not connected answers 1201 with its folder). ("", False): no shared folder."""
        size = self.wintypes.DWORD(1024)
        buffer = self.ctypes.create_unicode_buffer(size.value)
        code = self.mpr.WNetGetConnectionW(letter_of(letter) or letter, buffer, self.ctypes.byref(size))
        if code in (OK, CONNECTION_UNAVAIL) and buffer.value:
            return buffer.value, code == OK
        return "", False

    def letters(self) -> Dict[str, Dict[str, Any]]:
        out: Dict[str, Dict[str, Any]] = {}
        for code in range(ord("A"), ord("Z") + 1):
            letter = chr(code) + ":"
            remote, connected = self.remote(letter)
            if remote:
                out[letter] = {"remote": remote, "connected": connected}
        return out

    def user(self, name: str) -> str:
        size = self.wintypes.DWORD(512)
        buffer = self.ctypes.create_unicode_buffer(size.value)
        return buffer.value if self.mpr.WNetGetUserW(letter_of(name) or name, buffer, self.ctypes.byref(size)) == OK else ""

    def connect(self, letter: str, remote: str, account: str, password: str, seconds: float) -> int:
        def run() -> int:
            resource = self.NetResource()
            resource.dwType = self.RESOURCETYPE_DISK
            resource.lpLocalName = letter_of(letter) or None
            resource.lpRemoteName = remote
            return int(self.mpr.WNetAddConnection2W(self.ctypes.byref(resource), password or None, account or None, self.CONNECT_TEMPORARY))
        return _with_limit(run, seconds)

    def cancel(self, name: str, forget: bool = False) -> int:
        return _with_limit(lambda: int(self.mpr.WNetCancelConnection2W(letter_of(name) or name, self.CONNECT_UPDATE_PROFILE if forget else 0, False)), 5.0)

    def look(self, remote: str, seconds: float) -> int:
        def run() -> int:
            try:
                with os.scandir(remote.rstrip("\\") + "\\") as found:
                    next(found, None)
                return OK
            except OSError as error:
                return int(getattr(error, "winerror", 0) or (ACCESS_DENIED if isinstance(error, PermissionError) else -2))
        return _with_limit(run, seconds)

    def apart(self, account: str, password: str, line: str, cwd: Path, extra: Dict[str, str], seconds: float) -> Tuple[Optional[int], str]:
        from . import netonly

        return netonly.run(account, password, line, cwd, extra, seconds)

    def free(self) -> List[str]:
        bits = int(self.ctypes.windll.kernel32.GetLogicalDrives())  # type: ignore[attr-defined]
        held = self.letters()  # a remembered drive that is not connected has no bit, and its letter is not free
        return [letter for letter in LETTERS if not bits >> (ord(letter[0]) - 65) & 1 and letter not in held]

    def address(self, server: str, seconds: float = 2.0) -> Tuple[str, List[str]]:
        """The full name and the addresses of a server (DNS), within a time limit: ("", []) when it does not answer."""
        return _dns(server, seconds)

    def local(self, path: str) -> str:
        """The path to open for a file on a drive: on Windows, the path itself."""
        return path

    def read(self, path: str, limit: int) -> bytes:
        """The first `limit` bytes of a file on a drive. It can hang while the server does not answer: the caller runs it in a thread with a time limit (`gate.drives.body`)."""
        with open(path, "rb") as handle:
            return handle.read(limit)


def _dns(server: str, seconds: float) -> Tuple[str, List[str]]:
    import socket

    box: List[Tuple[str, List[str]]] = []

    def go() -> None:
        try:
            name, _aliases, addresses = socket.gethostbyname_ex(server)
            box.append((name, sorted(addresses)))
        except (OSError, UnicodeError):
            box.append(("", []))

    thread = threading.Thread(target=go, name="harness-dns", daemon=True)
    thread.start()
    thread.join(seconds)
    return box[0] if box else ("", [])


# --- the fake (tests, the lab board) ---------------------------------------------------------------------------------------------------------------------------

class FakeNet:
    """Drives and servers from a JSON file, as Windows would answer:
    `{"drives": {"Y:": {"remote", "account", "connected"}}, "servers": {"app-dev-01": {"accounts": {"testcorp\\\\dev-user": "<password>"}, "down": false, "hang": 0, "walls": ["\\\\app-dev-01\\e$"], "full": "...", "addresses": ["10.0.0.5"], "also": []}},
      "deviceless": [{"remote", "account"}], "disks": ["D:"], "calls": [...]}`. `walls`: folders no account may open; a drive with `busy` has a file open; `hang_look`: seconds a look takes. Every connect is logged in `calls` without its password (the tests read it)."""

    _lock = threading.Lock()

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def _read(self) -> Dict[str, Any]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        data.setdefault("drives", {})
        data.setdefault("servers", {})
        data.setdefault("deviceless", [])
        data.setdefault("calls", [])
        return data

    def _write(self, data: Dict[str, Any]) -> None:
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        os.replace(temp, self.path)

    @staticmethod
    def _session() -> Optional[List[str]]:
        """The account and password of a session of its own this process stands for (`apart`); None: the person's session."""
        from . import procenv

        text = procenv.getenv(LAB_SESSION) or ""
        return [str(one) for one in json.loads(text)] if text else None

    def apart(self, account: str, password: str, line: str, cwd: Path, extra: Dict[str, str], seconds: float) -> Tuple[Optional[int], str]:
        """The same command as on Windows, run here by a shell; its process sees no drive of the person's session and reaches a server with this account. `no_apart` in the file: it cannot start."""
        import subprocess

        if self._read().get("no_apart"):
            return None, "could not start with these credentials"
        try:
            done = subprocess.run(line, shell=True, cwd=str(cwd), env={**os.environ, **extra, LAB: str(self.path), LAB_SESSION: json.dumps([account, password])}, capture_output=True, text=True, timeout=seconds)  # noqa: S602 - the lab's own line
        except subprocess.TimeoutExpired:
            return None, f"no answer in {int(seconds)} s"
        return done.returncode, done.stdout + done.stderr

    def letters(self) -> Dict[str, Dict[str, Any]]:
        if self._session():
            return {}
        return {letter: {"remote": str(item.get("remote") or ""), "connected": item.get("connected", True) is not False} for letter, item in self._read()["drives"].items() if item.get("remote")}

    def remote(self, letter: str) -> Tuple[str, bool]:
        item = self.letters().get(letter_of(letter))
        return (item["remote"], item["connected"]) if item else ("", False)

    def user(self, name: str) -> str:
        item = self._read()["drives"].get(letter_of(name)) or {}
        return str(item.get("account") or "")

    def connect(self, letter: str, remote: str, account: str, password: str, seconds: float) -> int:
        data = self._read()
        server = data["servers"].get(server_of(remote))
        if server and float(server.get("hang") or 0) > 0:
            return _with_limit(lambda: (time.sleep(float(server["hang"])), BAD_NETPATH)[1], seconds)
        return _with_limit(lambda: self._connect(letter_of(letter), remote, account, password), seconds)

    def _connect(self, letter: str, remote: str, account: str, password: str) -> int:
        session = self._session()
        if session and not account:  # no account given: Windows uses the one of the session
            account, password = session
        with self._lock:
            data = self._read()
            data["calls"].append({"letter": letter, "remote": remote, "account": account, "at": time.time(), **({"apart": True} if session else {})})
            server = data["servers"].get(server_of(remote))
            code = self._answer({**data, "drives": {}, "deviceless": []} if session else data, server, letter, remote, account, password)
            if session:
                pass  # what a session of its own connects is not in the person's
            elif code == OK and letter:
                data["drives"][letter] = {"remote": remote, "account": account, "connected": True}
            elif code == OK:
                data["deviceless"].append({"remote": remote, "account": account})
            self._write(data)
            return code

    @staticmethod
    def _answer(data: Dict[str, Any], server: Optional[Dict[str, Any]], letter: str, remote: str, account: str, password: str) -> int:
        if not server:
            return BAD_NET_NAME
        if server.get("down"):
            return BAD_NETPATH
        held = data["drives"].get(letter) if letter else None
        if held and held.get("remote"):
            return ALREADY_ASSIGNED
        others = [item for item in list(data["drives"].values()) + data["deviceless"] if server_of(item.get("remote", "")) == server_of(remote) and item.get("connected", True) is not False]
        if any(str(item.get("account") or "").lower() != account.lower() for item in others):
            return CREDENTIAL_CONFLICT  # before the password: Windows refuses here, the server is not asked
        if str(server.get("locked") or "") == account.lower():
            return ACCOUNT_LOCKED
        if (server.get("accounts") or {}).get(account.lower()) != password:
            return INVALID_PASSWORD
        if FakeNet._walled(server, remote) and server.get("wall_at") != "look":
            return ACCESS_DENIED
        return OK

    @staticmethod
    def _walled(server: Dict[str, Any], remote: str) -> bool:
        return unc(remote).lower() in [unc(one).lower() for one in server.get("walls") or []]

    def look(self, remote: str, seconds: float) -> int:
        data = self._read()
        server = data["servers"].get(server_of(remote)) or {}

        def run() -> int:
            time.sleep(float(server.get("hang_look") or 0))
            return ACCESS_DENIED if self._walled(server, remote) else OK
        return _with_limit(run, seconds)

    def free(self) -> List[str]:
        data = self._read()
        return [letter for letter in LETTERS if letter not in data["drives"] and letter not in (data.get("disks") or [])]

    def cancel(self, name: str, forget: bool = False) -> int:
        if self._session():
            return OK
        with self._lock:
            data = self._read()
            letter = letter_of(name)
            if letter:
                if letter not in data["drives"]:
                    return NOT_CONNECTED
                if data["drives"][letter].get("busy"):
                    return OPEN_FILES
                data["drives"].pop(letter)
            else:
                before = len(data["deviceless"])
                data["deviceless"] = [item for item in data["deviceless"] if unc(item.get("remote", "")).lower() != unc(name).lower()]
                if len(data["deviceless"]) == before:
                    return NOT_CONNECTED
            self._write(data)
            return OK

    def local(self, path: str) -> str:
        """A file on a fake drive, as a file of this computer: the drive's `dir` stands for its shared folder (the lab puts scripts there). "" when it has none."""
        text = str(path or "").replace("/", "\\")
        for letter, item in self._read()["drives"].items():
            base = str(item.get("dir") or "")
            if not base:
                continue
            for start in (letter.lower(), str(item.get("remote") or "").lower()):
                if start and text.lower().startswith(start):
                    rest = text[len(start):].lstrip("\\")
                    return str(Path(base, *[part for part in rest.split("\\") if part]))
        return ""

    def read(self, path: str, limit: int) -> bytes:
        """As Windows would: a server with `hang_read` (seconds) does not answer that long (the lab's server that hangs while a script is read)."""
        text = str(path or "").replace("/", "\\").lower()
        with self._lock:  # the tests read which files a server was asked for
            data = self._read()
            data.setdefault("reads", []).append(text)
            self._write(data)
        for letter, item in self._read()["drives"].items():
            remote = str(item.get("remote") or "").lower()
            if remote and (text.startswith(letter.lower()) or text.startswith(remote)):
                wait = float((self._read()["servers"].get(server_of(remote)) or {}).get("hang_read") or 0)
                if wait:
                    time.sleep(wait)
                break
        local = self.local(path)
        if not local:
            raise OSError("no such file on the fake drive")
        with open(local, "rb") as handle:
            return handle.read(limit)

    def address(self, server: str, seconds: float = 2.0) -> Tuple[str, List[str]]:
        servers = self._read()["servers"]
        found = servers.get(str(server or "").lower())
        if not found:
            found = next((item for item in servers.values() if str(server or "").lower() in [str(one).lower() for one in item.get("also") or []]), None)
        if not found:
            return "", []
        return str(found.get("full") or server), sorted(str(one) for one in found.get("addresses") or [])


_OVERRIDE: List[Any] = []  # a test puts its own backend here


def backend() -> Optional[Any]:
    """The calls of this computer: a test's own, the lab's fake (`HARNESS_LAB_DRIVES`), the real ones on Windows; None elsewhere."""
    if _OVERRIDE:
        return _OVERRIDE[-1]
    from . import procenv

    lab = procenv.getenv(LAB) or ""
    if lab:
        return FakeNet(Path(lab))
    if os.name == "nt":
        try:
            return WinNet()
        except (OSError, AttributeError):
            return None
    return None


def lab_key() -> str:
    """The lab's fake file, as a prefix of what a process keeps about drives (tests change it within one process); "" on a person's computer."""
    from . import procenv

    return (procenv.getenv(LAB) or "") + "|"


def lab_drive_type(letter: str) -> int:
    """For the gate off Windows (`terminal.drive_type`): 4 (a shared folder) for a letter the lab's fake has, 3 (a disk of this computer) for any other. Reads the file only when the lab is set."""
    from . import procenv

    lab = procenv.getenv(LAB) or ""
    if not lab:
        return 3
    return 4 if letter_of(letter) in FakeNet(Path(lab)).letters() else 3
