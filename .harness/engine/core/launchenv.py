"""What the board's agent host needs at its start so that the agent's commands reach the tools of this computer (1.7.11; 1.8.x: the board's own host, H5).

The agent's terminal commands run in the agent host, which has the environment it was started with. So these are given when the board starts it (`extra`), never later
(a change restarts the host once no chat works):

  tool folders  `HARNESS_TOOL_PATH` in `.harness/.env`: folders put before PATH (a tool unpacked under the person's own folder, where PATH cannot be
                changed without an administrator).
  CA bundle     `.harness/certs/ca-bundle.pem`, made here (`make`): the public roots a Python tool ships with (`certifi`), and the certificates of
                the chain this computer builds for an outside address, through the proxy when there is one. A proxy that inspects TLS signs
                with the company's own CA: the system trusts it, a tool with its own list of roots does not. The file is named by the variables
                in `TRUST_VARS` (and by those a tool pack asks for, later). `HARNESS_CA_HOST` and `HARNESS_CA_PROXY` keep what it was made with.

Nothing here is a secret; it sits in `.harness/.env` beside the identities because `reinstall` carries that file, and the gate keeps the agent from it.
"""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import messages, pace, procenv
from . import connections as conn_core
from .paths import utc_now

PATH_KEY = "HARNESS_TOOL_PATH"
BUNDLE_KEY = "HARNESS_CA_BUNDLE"
HOST_KEY = "HARNESS_CA_HOST"
PROXY_KEY = "HARNESS_CA_PROXY"
MADE_KEY = "HARNESS_CA_MADE"
MCP_KEY = "HARNESS_MCP"  # allowed | blocked (1.7.17): may tool packs add MCP servers to VS Code here? Blocked unless the person says otherwise
BUNDLE = Path(".harness") / "certs" / "ca-bundle.pem"
RECIPE = ".harness/policies/computer.company.json"  # 1.7.31: from `company/tools/computer.json`; what every colleague's computer needs and holds no secret
RECIPE_SCHEMA = {"type": "object", "properties": {
    "ca_bundle": {"type": "object", "properties": {
        "host": {"type": "string", "pattern": r"^[A-Za-z0-9.\-]+(:\d{1,5})?$", "maxLength": 260},
        "proxy": {"type": "string", "pattern": r"^[A-Za-z0-9.\-\[\]:]+:\d{1,5}$", "maxLength": 260}}},
    "tool_folders": {"type": "array", "maxItems": 20, "items": {"type": "object", "required": ["label"], "properties": {
        "label": {"type": "string", "minLength": 1, "maxLength": 80}, "hint": {"type": "string", "maxLength": 400},
        "program": {"type": "string", "pattern": r"^[\w.\-]+$", "maxLength": 60}}}}}}
TRUST_VARS = ("REQUESTS_CA_BUNDLE",)  # Python tools (az, pip's requests); NODE_EXTRA_CA_CERTS and others when a tool pack asks for them
DEFAULT_HOST = "example.com"
HTTPS_PORT = 443
HOST_FORM = re.compile(r"^([A-Za-z0-9.\-]+)(?::(\d{1,5}))?$")  # `host`, or `host:port` for a server that is not on 443 (1.7.38)


def split_host(value: str) -> Tuple[str, int]:
    """`(host, port)` of `host` or `host:port`; the port is 443 when none is written. ValueError for anything else."""
    found = HOST_FORM.match(value.strip())
    port = int(found.group(2)) if found and found.group(2) else HTTPS_PORT
    if not found or not 0 < port < 65536:
        raise ValueError(value)
    return found.group(1), port
SECONDS = 20
PEM = re.compile(r"-----BEGIN CERTIFICATE-----\s+([A-Za-z0-9+/=\s]+?)\s+-----END CERTIFICATE-----")
ROOTS_SEARCH_DEPTH = 8  # certifi/cacert.pem sits a few folders down in a tool's own Python


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, **values)


# --- what is kept ---------------------------------------------------------------------------------------------------------------------------------------------

def settings(root: Path) -> Dict[str, Any]:
    env = conn_core.read_env(root)
    return {"paths": [item for item in env.get(PATH_KEY, "").split(os.pathsep) if item], "bundle": env.get(BUNDLE_KEY, ""), "host": env.get(HOST_KEY, ""),
            "proxy": env.get(PROXY_KEY, ""), "made": env.get(MADE_KEY, "")}


def mcp_allowed(root: Path) -> bool:
    return conn_core.read_env(root).get(MCP_KEY, "") == "allowed"


def detect_mcp() -> str:
    """What this computer's VS Code says about MCP, when it says it: "blocked" (an organization policy or the person's setting turns MCP off), else ""."""
    found: List[Any] = []
    if os.name == "nt":
        try:
            import winreg  # noqa: PLC0415 - Windows only

            for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                try:
                    with winreg.OpenKey(hive, r"SOFTWARE\Policies\Microsoft\VSCode") as key:
                        index = 0
                        while True:
                            try:
                                name, value, _kind = winreg.EnumValue(key, index)
                            except OSError:
                                break
                            if "mcp" in name.lower():
                                found.append(value)
                            index += 1
                except OSError:
                    continue
        except ImportError:
            pass
    settings = Path(procenv.getenv("APPDATA") or "") / "Code" / "User" / "settings.json" if os.name == "nt" else procenv.home() / ("Library/Application Support" if sys.platform == "darwin" else ".config") / "Code" / "User" / "settings.json"
    try:
        text = settings.read_text(encoding="utf-8")
        for key in ("chat.mcp.access", "chat.mcp.enabled"):
            hit = re.search(r'"' + re.escape(key) + r'"\s*:\s*("?)([\w-]+)\1', text)
            if hit:
                found.append(hit.group(2))
    except OSError:
        pass
    return "blocked" if any(str(value).lower() in ("none", "false", "0", "disabled") for value in found) else ""


def set_mcp(root: Path, allowed: bool) -> Dict[str, Any]:
    """The person says whether MCP may be used here; the tool packs' MCP servers are added to `.vscode/mcp.json`, or taken out (core.toolpacks)."""
    from . import toolpacks  # it reads this module

    conn_core.write_env(root, {MCP_KEY: "allowed" if allowed else "blocked"})
    return toolpacks.apply_mcp(root)


def bundle_path(root: Path) -> Optional[Path]:
    """The bundle that is kept, when it is there. Kept as a path inside the copy, so that `reinstall` carries it with `.harness/certs/`."""
    kept = settings(root)["bundle"]
    found = (root / kept) if kept and not Path(kept).is_absolute() else Path(kept) if kept else None
    return found if found and found.is_file() else None


def programs_in(folder: Path) -> List[str]:
    """The programs a folder holds, as PATH would find them (a few names, for the person to see it is the right folder)."""
    if not folder.is_dir():
        return []
    wanted = {".exe", ".cmd", ".bat", ".ps1"} if os.name == "nt" else None
    found = []
    for item in sorted(folder.iterdir()):
        if not item.is_file():
            continue
        if (wanted is not None and item.suffix.lower() in wanted) or (wanted is None and os.access(item, os.X_OK)):
            found.append(item.name)
    return found


def save_paths(root: Path, raw: List[str]) -> Dict[str, Any]:
    """Keep the tool folders. Each must be a folder that holds a program: a wrong line is refused, not kept."""
    paths: List[str] = []
    for item in raw:
        text = str(item).strip().strip('"')
        if not text or text in paths:
            continue
        folder = Path(procenv.expandvars(procenv.expanduser(text)))
        if not folder.is_absolute():
            raise ValueError(say("launch.path.relative", path=text))
        if not folder.is_dir():
            raise ValueError(say("launch.path.none", path=text))
        if not programs_in(folder):
            raise ValueError(say("launch.path.empty", path=text))
        paths.append(str(folder))
    conn_core.write_env(root, {PATH_KEY: os.pathsep.join(paths) or None})
    return {"paths": paths}


def add_folder(root: Path, program: str, raw: str) -> Dict[str, Any]:
    """"I installed it here" (1.7.37): add the folder to `HARNESS_TOOL_PATH` when it holds `program`, so the next check finds it. A folder without it is refused."""
    text = str(raw).strip().strip('"')
    folder = Path(procenv.expandvars(procenv.expanduser(text)))
    if not text or not folder.is_absolute():
        raise ValueError(say("launch.path.relative", path=text or "-"))
    if not folder.is_dir():
        raise ValueError(say("launch.path.none", path=text))
    if not shutil.which(program, path=str(folder)):
        raise ValueError(say("launch.path.noprogram", program=program, path=text))
    return save_paths(root, settings(root)["paths"] + [str(folder)])


def _program_rows(root: Path) -> List[Dict[str, Any]]:
    """The Programs block (1.7.37): one row per program a tool pack that is on needs, and who needs it; `python` first. Found on the PATH VS Code will get, with the place;
    a program not found carries the company recipe's hint for it, when there is one."""
    from . import toolpacks

    path = next((value for key, value in extra(root).items() if key.upper() == "PATH"), None)
    hints = {item["program"]: item for item in recipe(root)["tool_folders"] if item.get("program")}
    wanted: Dict[str, List[Dict[str, str]]] = {}
    for pack, rows in toolpacks.needs_report(root).items():
        for row in rows:
            who = {"pack": pack, "why": "signin" if row["why"].startswith("signin:") else "pack", "conn": row["why"][7:] if row["why"].startswith("signin:") else ""}
            if who not in wanted.setdefault(row["program"], []):
                wanted[row["program"]].append(who)
    for pack, item in toolpacks.active(root).items():  # (1.7.39, Windows) the program of a sign-in way a pack offers, before a connection uses it (`az` of az login): the pack's card points here, so its row is here
        try:
            declared = toolpacks.declared_needs(Path(item["folder"]), item["manifest"], path)
        except Exception:  # noqa: BLE001 - a pack with a faulty file says so in its own card
            continue
        for row in declared:
            if row["why"] == "signin" and not any(one["pack"] == pack and one["why"] == "signin" for one in wanted.get(row["program"], [])):
                wanted.setdefault(row["program"], []).append({"pack": pack, "why": "signin", "conn": ""})
    python = shutil.which("python3", path=path) or shutil.which("python", path=path) or sys.executable
    out = [{"program": "python", "found": bool(python), "path": python or "", "needed_by": [{"pack": "harness", "why": "pack", "conn": ""}], "hint": "", "label": ""}]
    for program, who in sorted(wanted.items()):
        where = toolpacks.locate(program, path)
        hint = hints.get(program) or {}
        out.append({"program": program, "found": bool(where), "path": where, "blocked": "" if where else toolpacks.blocked(program, path), "needed_by": who, "hint": hint.get("hint", ""), "label": hint.get("label", "")})
    return out


def drop_bundle(root: Path) -> Dict[str, Any]:
    target = root / BUNDLE
    if target.is_file():
        target.unlink()
    conn_core.write_env(root, {BUNDLE_KEY: None, HOST_KEY: None, PROXY_KEY: None, MADE_KEY: None})
    return {"dropped": True}


# --- what VS Code is started with ---------------------------------------------------------------------------------------------------------------------------

def trusted_by(root: Path) -> List[str]:
    """The variables that name the bundle: Python's, and those an installed tool pack asks for for its own program (1.7.12)."""
    from . import toolpacks  # it reads this module for its checks

    return list(dict.fromkeys(list(TRUST_VARS) + toolpacks.trust_vars(root)))


def tool_folders(root: Path) -> List[str]:
    from . import toolpacks  # it reads this module

    return list(dict.fromkeys([item for item in settings(root)["paths"] if Path(item).is_dir()] + toolpacks.bin_folders(root)))  # a tool pack's own programs come with it (1.7.17)


def extra(root: Path, environ: Optional[Dict[str, str]] = None, trust_vars: Optional[Tuple[str, ...]] = None) -> Dict[str, str]:
    """The variables the board adds when it starts its agent host: PATH with the tool folders first, each trust variable naming the bundle (when it is there),
    and the proxy when the board's own environment names none (`proxy_extra`)."""
    base = dict(procenv.environ() if environ is None else environ)
    kept = settings(root)
    out: Dict[str, str] = {}
    from . import toolpacks  # it reads this module

    folders = tool_folders(root)
    if folders:
        key = next((name for name in base if name.upper() == "PATH"), "PATH")  # Windows writes `Path`
        rest = [item for item in base.get(key, "").split(os.pathsep) if item and item not in folders]
        out[key] = os.pathsep.join(folders + rest)
    bundle = bundle_path(root)
    if bundle:
        for name in (trust_vars if trust_vars is not None else trusted_by(root)):
            out[name] = str(bundle)
    out.update(proxy_extra(root, base, look=environ is None))
    return out


PROXY_NAMES = ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy")
LOCAL_NAMES = ("localhost", "127.0.0.1", "::1")  # the board talks to its agent host on localhost: never through the proxy


def proxy_extra(root: Path, base: Dict[str, str], look: bool = True) -> Dict[str, str]:
    """H5: the proxy variables the agent host (and gh) need when the board's own environment has none, so the host reaches GitHub behind a proxy.
    A proxy in the environment is inherited as it is: nothing is added. Else the first of: the proxy the CA bundle was made with (Local, Network), the company's
    recipe, the system's own setting (`look`; the tests pass an environment and look at no system). The lower-case names too off Windows, where tools read either."""
    found, by = proxy_found(root, base, look)
    if not found or by == "environment":
        return {}
    url = "http://" + found
    out = {"HTTPS_PROXY": url, "HTTP_PROXY": url}
    if not (base.get("NO_PROXY") or base.get("no_proxy")):
        out["NO_PROXY"] = ",".join(dict.fromkeys(list(LOCAL_NAMES) + (system_bypass() if look else [])))
    if os.name != "nt":
        out.update({name.lower(): value for name, value in out.items()})
    return out


def proxy_found(root: Path, base: Optional[Dict[str, str]] = None, look: bool = True, fresh: bool = False) -> Tuple[str, str]:
    """`(host:port, by)` of the proxy the board's programs use, `("", "")` with none. `by` says where it was found: `environment` (inherited as it is), `saved` (this
    computer's Network setting), `company` (the recipe), then with `look`: `system` (the fixed setting), `script` (the system's answer by its configuration script), `git`."""
    env = dict(procenv.environ()) if base is None else base
    named = next((env[name] for name in PROXY_NAMES if env.get(name)), "")
    if named:
        return proxy_address(named), "environment"
    kept = settings(root)["proxy"]
    if kept:
        return kept, "saved"
    company = proxy_address(recipe(root)["proxy"])
    if company:
        return company, "company"
    if not look:
        return "", ""
    try:
        fixed = proxy_address(_system_proxies().get("https", ""))
    except Exception:  # noqa: BLE001 - a setting we cannot read is no proxy
        fixed = ""
    if fixed:
        return fixed, "system"
    slow = looked_up(fresh=fresh)
    return slow["found"], slow["by"]


def save_proxy(root: Path, raw: str) -> str:
    """Keep the proxy a person gave for this computer (the wizard's Copilot step; Settings, Network shows it): `host:port`. ValueError when it is not an address."""
    found = proxy_address(raw)
    if not found:
        raise ValueError(say("launchenv.proxy.bad", value=str(raw)[:80]))
    conn_core.write_env(root, {PROXY_KEY: found})
    return found


def checked_proxy(raw: str) -> str:
    """The proxy field of Settings, Network as `host:port`, or "" when it is empty. ValueError, with the plain reason, when it is not an address (W14-08: such a value was "Saved")."""
    text = str(raw or "").strip()
    found = proxy_address(text)
    if text and not found:
        raise ValueError(say("launchenv.proxy.bad", value=text[:80]))
    return found


def keep_proxy(root: Path, raw: str) -> bool:
    """Settings, Network, Save (W14-08): the proxy field as the person left it is this computer's proxy. Empty takes a kept one away; the value the board's programs use already
    (the environment, the system, the company's recipe) is not written again. ValueError when it is not an address. True when the setting changed."""
    found = checked_proxy(raw)
    kept = settings(root)["proxy"]
    if not found:
        if kept:
            conn_core.write_env(root, {PROXY_KEY: None})
        return bool(kept)
    if found == kept or found == proxy_found(root)[0]:
        return False
    save_proxy(root, found)
    return True


def system_bypass(platform: str = sys.platform) -> List[str]:
    """The addresses the system's proxy setting leaves out (Windows `ProxyOverride`, macOS exceptions), for NO_PROXY. [] when they cannot be read: a helper, never an error."""
    found: List[str] = []
    try:
        if platform == "win32":
            import winreg  # noqa: PLC0415 - Windows only

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as key:
                found = str(winreg.QueryValueEx(key, "ProxyOverride")[0] or "").split(";")
        elif platform == "darwin":
            read = getattr(urllib.request, "_get_proxy_settings", None)  # macOS only: what urllib itself reads
            found = [str(item) for item in ((read() if read else {}).get("exceptions") or ())]
    except Exception:  # noqa: BLE001 - no bypass list is no bypass list
        return []
    return [item.strip() for item in found if item.strip() and item.strip() != "<local>" and re.match(r"^[A-Za-z0-9.*\-\[\]:/]+$", item.strip())][:50]


LOOK_KEEP_S = 300.0  # how long an answer of the slower sources below is kept in this process (the board asks at every `extra`)
LOOK_WAIT_S = 5.0  # the longest wait for Windows' answer: a script that cannot be fetched may hang for much longer
GIT_CONFIG_MAX = 256 * 1024
_LOOKED: Dict[str, Any] = {"at": 0.0, "found": "", "by": ""}


def detect_proxy(environ: Optional[Dict[str, str]] = None) -> str:
    """`host:port` of the HTTPS proxy this computer names, or "". The environment; then (with no environment passed) the system's fixed setting, what the
    system answers for GitHub through its automatic configuration script (`script_proxy`, Windows), and the person's git setting (`git_proxy`)."""
    env = procenv.environ() if environ is None else environ
    found = proxy_address(env.get("HTTPS_PROXY") or env.get("https_proxy") or "")
    if found or environ is not None:
        return found
    try:
        found = proxy_address(_system_proxies().get("https", ""))
    except Exception:  # noqa: BLE001 - a setting we cannot read is no proxy
        found = ""
    return found or looked_up()["found"]


def looked_up(now: Optional[float] = None, fresh: bool = False) -> Dict[str, Any]:
    """`{"found": host:port or "", "by": "script" | "git" | ""}` from the two sources that cost more than a read of a setting, kept for `LOOK_KEEP_S`."""
    import time

    at = time.monotonic() if now is None else now
    if fresh or not _LOOKED["at"] or at - _LOOKED["at"] > LOOK_KEEP_S:
        found, by = script_proxy(), "script"
        if not found:
            found, by = git_proxy(), "git"
        _LOOKED.update(at=at or 1e-9, found=found, by=by if found else "")
    return {"found": _LOOKED["found"], "by": _LOOKED["by"]}


def script_proxy(url: str = "https://github.com/", platform: str = sys.platform, ask: Optional[Callable[[str], str]] = None) -> str:
    """What the system answers for `url` when its proxy is set by an automatic configuration script (PAC), which Python cannot read by itself: `host:port`, or ""
    (no script, direct, not Windows, no answer in `LOOK_WAIT_S`). The system runs the script; this only asks. A helper: never an error."""
    if platform != "win32":
        return ""
    import threading

    box: List[str] = []

    def work() -> None:
        try:
            box.append((ask or _winhttp_answer)(url))
        except Exception:  # noqa: BLE001 - no answer is no proxy
            box.append("")

    thread = threading.Thread(target=work, name="proxy-look", daemon=True)
    thread.start()
    thread.join(pace.scaled(LOOK_WAIT_S))
    return first_proxy(box[0] if box else "")


def first_proxy(answer: str) -> str:
    """The first `host:port` of a system answer (`a:1;b:2`, `https=a:1 http=b:2`, `PROXY a:1`), "" when it names none."""
    parts = [part for part in re.split(r"[;,\s]+", str(answer or "").strip()) if part]
    for part in sorted(parts, key=lambda item: 0 if item.lower().startswith("https=") else 1 if "=" not in item else 2):
        found = proxy_address(part.rpartition("=")[2])
        if found:
            return found
    return ""


def _winhttp_answer(url: str) -> str:  # pragma: no cover - Windows only; the calls are those the company-PC probe ran (2026-12-09)
    """Windows' own answer for `url` by the person's configuration script: the proxy list, or "" for direct or no script."""
    import ctypes
    from ctypes import wintypes

    class Person(ctypes.Structure):
        _fields_ = [("fAutoDetect", wintypes.BOOL), ("lpszAutoConfigUrl", wintypes.LPWSTR), ("lpszProxy", wintypes.LPWSTR), ("lpszProxyBypass", wintypes.LPWSTR)]

    class Options(ctypes.Structure):
        _fields_ = [("dwFlags", wintypes.DWORD), ("dwAutoDetectFlags", wintypes.DWORD), ("lpszAutoConfigUrl", wintypes.LPCWSTR), ("lpvReserved", ctypes.c_void_p),
                    ("dwReserved", wintypes.DWORD), ("fAutoLogonIfChallenged", wintypes.BOOL)]

    class Info(ctypes.Structure):
        _fields_ = [("dwAccessType", wintypes.DWORD), ("lpszProxy", wintypes.LPWSTR), ("lpszProxyBypass", wintypes.LPWSTR)]

    winhttp = ctypes.WinDLL("winhttp", use_last_error=True)
    winhttp.WinHttpOpen.restype = ctypes.c_void_p
    winhttp.WinHttpOpen.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
    winhttp.WinHttpGetProxyForUrl.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, ctypes.POINTER(Options), ctypes.POINTER(Info)]
    winhttp.WinHttpGetProxyForUrl.restype = wintypes.BOOL
    winhttp.WinHttpGetIEProxyConfigForCurrentUser.argtypes = [ctypes.POINTER(Person)]
    winhttp.WinHttpGetIEProxyConfigForCurrentUser.restype = wintypes.BOOL
    winhttp.WinHttpCloseHandle.argtypes = [ctypes.c_void_p]
    person = Person()
    if not winhttp.WinHttpGetIEProxyConfigForCurrentUser(ctypes.byref(person)) or not person.lpszAutoConfigUrl:
        return ""
    session = winhttp.WinHttpOpen("harness", 1, None, None, 0)  # 1: the session itself uses no proxy
    if not session:
        return ""
    try:
        info = Info()
        options = Options(2, 0, person.lpszAutoConfigUrl, None, 0, True)  # 2: by the script at this address
        if not winhttp.WinHttpGetProxyForUrl(session, url, ctypes.byref(options), ctypes.byref(info)):
            return ""
        return str(info.lpszProxy or "") if info.dwAccessType == 3 else ""  # 3: a named proxy
    finally:
        winhttp.WinHttpCloseHandle(session)


def git_config_files(environ: Optional[Dict[str, str]] = None, home: Optional[Path] = None) -> List[Path]:
    env = procenv.environ() if environ is None else environ
    base = Path(home) if home is not None else procenv.home()
    named = env.get("GIT_CONFIG_GLOBAL")
    if named:
        return [Path(named)]
    return [Path(env.get("XDG_CONFIG_HOME") or base / ".config") / "git" / "config", base / ".gitconfig"]  # git reads both; the second wins


def git_proxy(files: Optional[List[Path]] = None) -> str:
    """`http.proxy` of the person's own git settings (`[http]`, or `[http "https://github.com…"]`, which wins), read from the files: no process is started.
    "" when there is none or a file cannot be read. Included files and the system-wide file are not followed."""
    plain = named = ""
    for path in (git_config_files() if files is None else files):
        try:
            with open(path, "rb") as handle:
                text = handle.read(GIT_CONFIG_MAX).decode("utf-8", "replace")
        except OSError:
            continue
        section = ""
        for line in text.splitlines():
            line = line.strip()
            head = re.match(r'^\[\s*([A-Za-z0-9.\-]+)(?:\s+"([^"]*)")?\s*\]', line)
            if head:
                section = head.group(1).lower() + ("\n" + head.group(2) if head.group(2) is not None else "")
                line = line[head.end():].strip()
            pair = re.match(r'^proxy\s*=\s*"?([^"#;]*)"?', line, re.IGNORECASE)
            if not pair or not section.startswith("http"):
                continue
            raw = pair.group(1).strip()
            value = "" if raw.lower().startswith("socks") else proxy_address(raw)  # the variables we set name an HTTP proxy
            if section == "http":
                plain = value
            elif section.split("\n")[0] == "http" and re.match(r"^https://github\.com(/|$)", section.split("\n", 1)[1]):
                named = value
    return named or plain


def _system_proxies() -> Dict[str, str]:
    """What this computer names as proxies. `urllib.request.getproxies` reads the process's own environment first; under an override (`procenv`) that is another process's, and the environment was read through
    `procenv` already, so only the system's own setting (the registry on Windows, the network settings on macOS) is read here."""
    if procenv.active():
        read = getattr(urllib.request, "getproxies_registry", None) or getattr(urllib.request, "getproxies_macosx_sysconf", None)
        return dict(read()) if read else {}
    return urllib.request.getproxies()


def proxy_address(text: str) -> str:
    """`http://127.0.0.1:9000/` → `127.0.0.1:9000`; "" when it is not an address."""
    text = str(text or "").strip()
    text = re.sub(r"^[a-z]+://", "", text).split("/")[0].split("@")[-1]
    return text if re.match(r"^[A-Za-z0-9.\-\[\]:]+:\d{1,5}$", text) and 0 < int(text.rsplit(":", 1)[1]) <= 65535 else ""  # W14-08: port 99999 was taken


def pem_blocks(text: str) -> List[str]:
    """Each certificate of a PEM text, as one block with a line break every 64 characters."""
    out = []
    for body in PEM.findall(text or ""):
        flat = re.sub(r"\s+", "", body)
        out.append("-----BEGIN CERTIFICATE-----\n" + "\n".join(flat[i:i + 64] for i in range(0, len(flat), 64)) + "\n-----END CERTIFICATE-----\n")
    return out


def der_to_pem(der: bytes) -> str:
    return pem_blocks("-----BEGIN CERTIFICATE-----\n" + base64.b64encode(der).decode("ascii") + "\n-----END CERTIFICATE-----")[0]


def _key(block: str) -> str:
    return hashlib.sha256(re.sub(r"\s+", "", block).encode("ascii")).hexdigest()


def merge(*groups: List[str]) -> List[str]:
    """The certificates of all groups, each once, in the order first seen."""
    seen, out = set(), []
    for group in groups:
        for block in group:
            if _key(block) not in seen:
                seen.add(_key(block))
                out.append(block)
    return out


def base_roots(paths: List[str]) -> Tuple[str, List[str]]:
    """The public roots to start from: a tool's own `certifi/cacert.pem` under a tool folder (the list that tool trusts today), else this Python's
    `certifi`, else the file this Python's OpenSSL reads. `(where, blocks)`; ("", []) when there is none."""
    for folder in paths:
        top = Path(folder).parent  # az's bin\ sits beside Lib\site-packages\certifi
        for found in _find(top, "cacert.pem", ROOTS_SEARCH_DEPTH):
            if found.parent.name == "certifi" and "_vendor" not in found.parts:  # pip's own copy is not the list the tool uses
                return str(found), pem_blocks(found.read_text(encoding="ascii", errors="ignore"))
    try:
        spec = importlib.util.find_spec("certifi")  # found, not imported: the engine needs no package beyond the standard library
    except (ImportError, ValueError):
        spec = None
    if spec and spec.origin and (Path(spec.origin).parent / "cacert.pem").is_file():
        where = Path(spec.origin).parent / "cacert.pem"
        return str(where), pem_blocks(where.read_text(encoding="ascii", errors="ignore"))
    cafile = ssl.get_default_verify_paths().cafile
    if cafile and Path(cafile).is_file():
        return cafile, pem_blocks(Path(cafile).read_text(encoding="ascii", errors="ignore"))
    return "", []


MAC_KEYCHAINS = ("/Library/Keychains/System.keychain", "/System/Library/Keychains/SystemRootCertificates.keychain")


def system_roots(platform: str = sys.platform, run: Callable[..., Any] = subprocess.run) -> List[str]:
    """The roots the system itself trusts, when a tool's list leaves them out: on a Mac the system keychains (a company's own root is put there by its
    device management). Windows needs none: the chain it builds ends in the root of its own store. Linux: the file OpenSSL reads has them already."""
    if platform != "darwin":
        return []
    try:
        done = run(["security", "find-certificate", "-a", "-p", *MAC_KEYCHAINS], capture_output=True, text=True, timeout=pace.scaled(SECONDS))
    except (OSError, subprocess.SubprocessError):
        return []
    return pem_blocks(done.stdout or "")


def _find(top: Path, name: str, depth: int, budget: int = 20000):
    """Files called `name` under `top`, the shallowest first (a tool's own Python before one deep in a sub-environment), looking into at most `budget` folders."""
    level = [top] if top.is_dir() else []
    for _ in range(depth + 1):
        following = []
        for folder in level:
            budget -= 1
            if budget < 0:
                return
            try:
                items = sorted(folder.iterdir())
            except OSError:
                continue
            for item in items:
                if item.name == name and item.is_file():
                    yield item
                elif item.is_dir() and not item.is_symlink():
                    following.append(item)
        level = following


WINDOWS_CHAIN = r"""
$h = '__HOST__'; $port = __PORT__; $p = '__PROXY__'
$global:zchain = @(); $global:zerr = ''
$cb = [Net.Security.RemoteCertificateValidationCallback]{ param($s, $c, $ch, $e) $global:zerr = "$e"; $global:zchain = @($ch.ChainElements | ForEach-Object { $_.Certificate }); $true }
if ($p) { $hp = $p.Split(':'); $tcp = [Net.Sockets.TcpClient]::new($hp[0], [int]$hp[1]); $ns = $tcp.GetStream()
  $req = [Text.Encoding]::ASCII.GetBytes("CONNECT ${h}:${port} HTTP/1.1`r`nHost: ${h}:${port}`r`n`r`n"); $ns.Write($req, 0, $req.Length)
  $one = New-Object byte[] 1; $head = ''
  while (-not $head.EndsWith("`r`n`r`n")) { if ($ns.Read($one, 0, 1) -le 0) { break }; $head += [char]$one[0] }
  if ($head -notmatch '^HTTP/1\.[01] 2') { "PROXY " + ($head -split "`r`n")[0]; exit 3 } }
else { $tcp = [Net.Sockets.TcpClient]::new($h, $port); $ns = $tcp.GetStream() }
$ssl = [Net.Security.SslStream]::new($ns, $false, $cb); $ssl.AuthenticateAsClient($h); $tcp.Close()
"TRUST $zerr"
$zchain | ForEach-Object { "-----BEGIN CERTIFICATE-----`n" + [Convert]::ToBase64String($_.RawData, 'InsertLineBreaks') + "`n-----END CERTIFICATE-----" }
"""


_UNREACHED = re.compile(r"errno=\d+|refused|timed? ?out|unreachable|No connection could be made|getaddrinfo|Name or service not known|nodename nor servname|could not be resolved|No such host", re.IGNORECASE)


def chain_failed(said: str, host: str, proxy: str) -> ValueError:
    """Why no chain was read, for a person: nothing answered at the proxy (or at the address, with no proxy), or git-style raw words when it was something else (`errno=61` means nothing to a person)."""
    if _UNREACHED.search(said):
        return ValueError(say("launch.ca.unreached.proxy", where=proxy) if proxy else say("launch.ca.unreached.host", where=host))
    return ValueError(say("launch.ca.chain.failed", said=said[:300]))


def chain_windows(host: str, proxy: str, run: Callable[..., Any] = subprocess.run) -> Tuple[List[str], str]:
    """The chain Windows builds for `host`, through `proxy` when given (the root from the system's store included). `(blocks, trust)`: trust is
    "None" when Windows trusts it, else the reason (RemoteCertificateChainErrors, ...)."""
    # The values go into the script's text: `-Command <script> <args>` hands the script no $args. Both were checked to hold no quote (make, proxy_address).
    host, port = split_host(host)
    script = WINDOWS_CHAIN.replace("__HOST__", host).replace("__PORT__", str(port)).replace("__PROXY__", proxy)
    done = run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True, text=True, timeout=pace.scaled(SECONDS),
               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    out = done.stdout or ""
    found = re.search(r"^PROXY (.*)$", out, re.MULTILINE)
    if found:
        raise ValueError(say("launch.ca.proxy.refused", said=found.group(1).strip()))
    trust = re.search(r"^TRUST (.*)$", out, re.MULTILINE)
    blocks = pem_blocks(out)
    if not trust or not blocks:  # no chain read: say why, never "None" (the system trusted nothing it was shown)
        raise chain_failed(((done.stderr or out).strip().splitlines() or ["-"])[-1], host, proxy)
    return blocks, trust.group(1).strip() or "None"


def chain_openssl(host: str, proxy: str, run: Callable[..., Any] = subprocess.run) -> Tuple[List[str], str]:
    """The chain the server (or the proxy in its place) sends, read with `openssl s_client`. It may stop before the root: the root comes from the
    system's own list then."""
    program = shutil.which("openssl")
    if not program:
        raise ValueError(say("launch.ca.no_openssl"))
    host, port = split_host(host)
    argv = [program, "s_client", "-showcerts", "-servername", host, "-connect", f"{host}:{port}"] + (["-proxy", proxy] if proxy else [])
    done = run(argv, input="", capture_output=True, text=True, timeout=pace.scaled(SECONDS))
    blocks = pem_blocks(done.stdout or "")
    if not blocks:
        raise chain_failed(((done.stderr or "").strip().splitlines() or ["-"])[-1], host, proxy)
    verify = re.search(r"Verify return code: (\d+) \(([^)]*)\)", done.stdout or "")
    return blocks, ("None" if verify and verify.group(1) == "0" else (verify.group(2) if verify else "?"))


def chain(host: str, proxy: str) -> Tuple[List[str], str]:
    return chain_windows(host, proxy) if os.name == "nt" else chain_openssl(host, proxy)


def check(bundle: Path, host: str, proxy: str, timeout: Optional[float] = None) -> Tuple[bool, str]:
    """Can a tool that trusts only this bundle reach `host` (through `proxy`)? The same check as az's Python makes. `(ok, why)`."""
    timeout = pace.scaled(SECONDS) if timeout is None else timeout
    context = ssl.create_default_context(cafile=str(bundle))
    try:
        host, wanted = split_host(host)
        if proxy:
            name, port = proxy.rsplit(":", 1)
            raw = socket.create_connection((name.strip("[]"), int(port)), timeout=timeout)
            raw.sendall(f"CONNECT {host}:{wanted} HTTP/1.1\r\nHost: {host}:{wanted}\r\n\r\n".encode("ascii"))
            head = b""
            while b"\r\n\r\n" not in head:
                piece = raw.recv(1)
                if not piece:
                    break
                head += piece
            if not re.match(rb"^HTTP/1\.[01] 2", head):
                raw.close()
                return False, say("launch.ca.proxy.refused", said=head.split(b"\r\n")[0].decode("latin-1"))
        else:
            raw = socket.create_connection((host, wanted), timeout=timeout)
        with context.wrap_socket(raw, server_hostname=host):
            return True, ""
    except ssl.SSLCertVerificationError as error:
        return False, str(error.verify_message or error)
    except (OSError, ValueError) as error:
        return False, str(error)


def verify_with(trial: Path, certs: List[str], host: str, proxy: str, verify: Callable[[Path, str, str], Tuple[bool, str]]) -> Tuple[bool, str]:
    trial.write_text("".join(certs), encoding="ascii")
    return verify(trial, host, proxy)


def make(root: Path, host: str = "", proxy: Optional[str] = None, get_chain: Callable[[str, str], Tuple[List[str], str]] = chain,
         verify: Callable[[Path, str, str], Tuple[bool, str]] = check, own_roots: Callable[[], List[str]] = system_roots) -> Dict[str, Any]:
    """Make the bundle: the public roots, then every certificate of the chain but the first (the site's own). Kept only when the check passes with it,
    so a bundle that would not help never replaces one that does."""
    host = (host or DEFAULT_HOST).strip()
    try:
        split_host(host)
    except ValueError:
        raise ValueError(say("launch.ca.host.bad", host=host)) from None
    proxy = detect_proxy() if proxy is None else proxy_address(proxy) if proxy.strip() else ""
    paths = settings(root)["paths"]
    where, roots = base_roots(paths)
    blocks, trust = get_chain(host, proxy)
    added = blocks[1:]
    target = root / BUNDLE
    target.parent.mkdir(parents=True, exist_ok=True)
    trial = target.with_suffix(".tmp")
    certs = merge(roots, added)
    ok, why = verify_with(trial, certs, host, proxy, verify)
    system = 0
    if not ok:  # the chain stopped before its root (the proxy did not send it): the system's own roots may have it
        more = merge(certs, own_roots())
        system = len(more) - len(certs)
        if system:
            certs = more
            ok, why = verify_with(trial, certs, host, proxy, verify)
    out = {"host": host, "proxy": proxy, "roots": where, "n_roots": len(roots), "added": len(added), "system": system if ok else 0, "n": len(certs), "trust": trust, "ok": ok, "why": why}
    if not ok:
        trial.unlink()
        return out
    os.replace(trial, target)
    conn_core.write_env(root, {BUNDLE_KEY: BUNDLE.as_posix(), HOST_KEY: host, PROXY_KEY: proxy or None, MADE_KEY: utc_now()})
    return out


# --- what Settings (Programs, Network) shows ---------------------------------------------------------------------------------------------------------------------------------

_FAULT = re.compile(r"^\$(?P<path>[^:]*): (?P<what>.*)$", re.S)
_REASONS = {"host": "may hold letters, digits, dots and hyphens, and a port after a colon (`host:port`)", "proxy": "must look like `host:port`, for example `127.0.0.1:9000`"}


def _plain_fault(item: str) -> str:
    """One sentence for one fault of `schema.validate`: the key, then what is wrong. (The raw text holds a regex; its `$` must stay as it is.)"""
    found = _FAULT.match(item)
    if not found:
        return item
    path, what = found.group("path").lstrip("."), found.group("what")
    key = path.replace("[", ".").replace("]", "").split(".")[-1] if path else ""
    where = f"`{path}`" if path else "the file"
    if what.startswith("missing required key"):
        return f"{where} lacks the key {what.split('key', 1)[1].strip().replace(chr(39), chr(96))}"
    if "does not match" in what:
        return f"{where} {_REASONS.get(key, 'is not in the form expected')}"
    if what.startswith("expected"):
        return f"{where} has the wrong kind of value ({what.replace('expected ', 'wanted ')})"
    if "characters" in what or "items" in what:
        return f"{where} is {what}" if "longer" in what or "shorter" in what else f"{where} has {what}"
    return f"{where}: {what}"


def recipe_errors(data: Any) -> List[str]:
    """What is wrong in a `computer.json`, in words that name the key; [] when it is right."""
    from . import schema

    if not isinstance(data, dict):
        return ["the file is not a JSON object"]
    errors = [_plain_fault(item) for item in schema.validate(data, RECIPE_SCHEMA)]
    for key in data:
        if key not in RECIPE_SCHEMA["properties"]:
            errors.append(f"unknown key `{key}` (it holds `ca_bundle` and `tool_folders`)")
    if isinstance(data.get("ca_bundle"), dict):
        errors += [f"ca_bundle: unknown key `{key}`" for key in data["ca_bundle"] if key not in ("host", "proxy")]
    return errors


def recipe(root: Path) -> Dict[str, Any]:
    """The company's recipe for this computer: `{"host", "proxy", "tool_folders": [{label, hint, program}], "error"}`. Empty with no file; a file with faults gives every fault, joined, and no values."""
    out: Dict[str, Any] = {"host": "", "proxy": "", "tool_folders": [], "error": ""}
    path = root / RECIPE
    if not path.is_file():
        return out
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        out["error"] = str(error)
        return out
    errors = recipe_errors(data)
    if errors:
        out["error"] = "; ".join(errors)
        return out
    out["host"] = str((data.get("ca_bundle") or {}).get("host") or "")
    out["proxy"] = str((data.get("ca_bundle") or {}).get("proxy") or "")
    out["tool_folders"] = [{"label": str(item["label"]), "hint": str(item.get("hint") or ""), **({"program": str(item["program"])} if item.get("program") else {})} for item in data.get("tool_folders") or []]
    return out


def state(root: Path) -> Dict[str, Any]:
    kept = settings(root)
    bundle = bundle_path(root)
    n = len(pem_blocks(bundle.read_text(encoding="ascii", errors="ignore"))) if bundle else 0
    return {"programs": _program_rows(root), "paths": [{"path": item, "found": Path(item).is_dir(), "programs": programs_in(Path(item))[:8]} for item in kept["paths"]],
            "bundle": {"path": str(bundle) if bundle else "", "n": n, "host": kept["host"], "proxy": kept["proxy"], "made": kept["made"],
                       "vars": trusted_by(root)},
            "proxy": detect_proxy(), "recipe": recipe(root), "default_host": DEFAULT_HOST, "mcp": {"allowed": mcp_allowed(root), "detected": detect_mcp(),
            "set": bool(conn_core.read_env(root).get(MCP_KEY))}}
