"""The CLI way (1.10): the board reaches the model through Copilot CLI (`copilot --acp`) instead of its own agent host (`code agent host`).

- Who picks it: the person, on this computer only: `copilot_way` in `user.override.json` (`host`, the default, or `cli`). Settings, You, Copilot writes it.
- It is used only when Copilot CLI is found here and is new enough (`core.acp`); else the board stays on the host way, and `way()` says why.
- `CliHost` stands where `agenthost.Host` stands in `vslink`: start, wait, status, stop, restart, stale. Its connection is the bridge's (`core.acpbridge`): the board talks AHP to it.
- The child gets the board's environment as the host does (Local's tool folders, CA bundle and proxy, the board's mark, the identities chosen), its own COPILOT_HOME under
  `.harness/runtime/copilot-cli/`, and the path of the providers file (an API key) when there is one. The board never reads that file, nor any token: Copilot CLI signs in itself.
"""

from __future__ import annotations

import json
import os
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from core import acp, acpbridge, agenthost, ahp, config, copilot_events, launchenv, shortcmd
from core import connections as conn_core

WAY_KEY = "copilot_way"  # in the policy `user` (user.override.json: this computer only)
WAYS = ("host", "cli")
REPLAYED = acpbridge.REPLAYED  # the mark of an action that repeats a loaded chat's history (`vslink._replay_new`)
CARRIED_FILE = "carried.json"  # in the board's CLI home: what the last change of way carried (`carry`)
FOUND_FOR = 60.0  # seconds a look for Copilot CLI (files, and one `copilot --version`) is kept

_found_lock = threading.Lock()
_found: Dict[str, Any] = {}


def chosen(root: Path) -> str:
    """The way the person picked: `host` (the default) or `cli`."""
    value = config.policy_or_empty(root, "user").get(WAY_KEY)
    return value if value in WAYS else WAYS[0]


def copilot(root: Path, environ: Optional[Dict[str, str]] = None, version_of: Callable[[str], str] = acp.version_of, now: Callable[[], float] = time.monotonic) -> Dict[str, Any]:
    """Is Copilot CLI here: `{found, path, version, too_old, off, providers}`. `providers` is what the file of the API key looks like from outside (`acp.providers_state`), never its contents.
    Kept for `FOUND_FOR` seconds (a page asks often; `copilot --version` takes about half a second)."""
    own = environ is None  # only a look at this process's own environment is kept
    environ = dict(os.environ if environ is None else environ)
    key = str(root)
    with _found_lock:
        held = _found.get(key)
        if own and held and 0 <= now() - held[0] < FOUND_FOR:
            return dict(held[1])
    off = acp.switched_off(environ)
    path = None if off else acp.find_copilot(environ, folders=launchenv.tool_folders(root))
    version = version_of(path) if path else ""
    out = {"found": bool(path), "path": path or "", "version": version, "too_old": bool(path) and acp.too_old(version), "off": off,
           "providers": acp.providers_state(acp.providers_path(environ))}
    if own:
        with _found_lock:
            _found[key] = (now(), dict(out))
    return out


def forget() -> None:
    """The next `copilot()` looks again (the person just installed or updated Copilot CLI)."""
    with _found_lock:
        _found.clear()


def way(root: Path, found: Optional[Dict[str, Any]] = None) -> Dict[str, str]:
    """The way the board uses now: `{way, chosen, why}`. `why` is "" when it is the way chosen, else `off`, `not-found` or `too-old` (the board stays on the host way)."""
    picked = chosen(root)
    if picked != "cli":
        return {"way": "host", "chosen": picked, "why": ""}
    found = found if found is not None else copilot(root)
    why = "off" if found.get("off") else "not-found" if not found.get("found") else "too-old" if found.get("too_old") else ""
    return {"way": "host" if why else "cli", "chosen": picked, "why": why}


def host_home() -> Path:
    """Copilot's home on the host way: the person's own (`~/.copilot`, or COPILOT_HOME)."""
    return copilot_events.home()


def carry(root: Path, to: str, chats: List[Tuple[str, str]], host: Optional[Path] = None) -> List[Dict[str, str]]:
    """The person changed the way: the chats of the open tasks go along. `chats`: (the address the board knows the chat by, its Copilot session id).
    A Copilot session is one folder, `session-state/<id>/`, and both ways read it (measured, spike S2): the folder is copied from the home of the way that is left to the home of
    the way `to` (`cli`: the board's own; `host`: the person's). The one left stays where it is. A folder that is already there is replaced only when the one that comes has the
    newer record (the chat went on over here); it is put in place whole (copied beside, then renamed), never half.
    To the CLI way, the chat keeps the address the board knows it by (`board-sessions.json`), so the task stays bound to it.
    One line per chat: {id, did: copied | kept (already there, not older) | missing (no folder to copy) | failed | refused (not a session id), why}."""
    cli = acpbridge.home_of(root)
    other = Path(host) if host is not None else host_home()
    source, target = (other, cli) if to == "cli" else (cli, other)
    out: List[Dict[str, str]] = []
    names: Dict[str, str] = {}
    path = cli / acpbridge.MAP_FILE
    try:
        kept = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        kept = {}
    kept = {str(key): str(value) for key, value in kept.items()} if isinstance(kept, dict) else {}
    pairs = [(str(address or ""), str(sid or "")) for address, sid in chats]
    if to != "cli":  # a chat the board made on the CLI way: its Copilot id is the one kept under its address
        pairs += [(address, kept[address]) for address, _sid in pairs if address in kept]
    done: set = set()
    for address, sid in pairs:
        if not sid or sid in done:
            continue
        done.add(sid)
        if not acpbridge.SID_OK.match(sid):
            out.append({"id": sid, "did": "refused", "why": "not a session id"})
            continue
        here, there = source / "session-state" / sid, target / "session-state" / sid
        if here.is_dir() and not here.is_symlink():
            try:
                if there.exists() and _record_time(there) >= _record_time(here):
                    out.append({"id": sid, "did": "kept", "why": ""})
                else:
                    _put(here, there)
                    out.append({"id": sid, "did": "copied", "why": ""})
            except OSError as error:
                out.append({"id": sid, "did": "failed", "why": f"{type(error).__name__}: {error}"[:200]})
                continue
        elif not there.is_dir():
            out.append({"id": sid, "did": "missing", "why": ""})
            continue
        if to == "cli" and address:
            names[str(address)] = sid
    if names:
        taken = set(kept.values())
        kept.update({address: sid for address, sid in names.items() if address not in kept and sid not in taken})  # an id that has an address keeps it
        try:
            cli.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(kept, indent=1), encoding="utf-8")
        except OSError:
            pass
    if out:
        try:
            cli.mkdir(parents=True, exist_ok=True)
            (cli / CARRIED_FILE).write_text(json.dumps({"at": time.time(), "to": to, "chats": out}, indent=1), encoding="utf-8")
        except OSError:
            pass
    return out


def _record_time(folder: Path) -> float:
    try:
        return max((item.stat().st_mtime for item in folder.iterdir() if item.is_file()), default=0.0)
    except OSError:
        return 0.0


def _put(here: Path, there: Path) -> None:
    there.parent.mkdir(parents=True, exist_ok=True)
    coming, going = there.with_name(there.name + ".coming"), there.with_name(there.name + ".going")
    for left in (coming, going):
        shutil.rmtree(left, ignore_errors=True)
    shutil.copytree(here, coming, symlinks=True)
    if there.exists():
        there.rename(going)
    coming.rename(there)
    shutil.rmtree(going, ignore_errors=True)


class CliHost:
    """What `vslink` holds for its own host on the CLI way: one `copilot --acp` and the bridge in front of it. Same calls as `agenthost.Host` where `vslink` makes them."""

    def __init__(self, root: Path, program: str, extra: Optional[Callable[[], Dict[str, str]]] = None, identities: Optional[Callable[[], Dict[str, Any]]] = None,
                 path: Optional[Callable[[], str]] = None, bridge_factory: Callable[..., Any] = acpbridge.Bridge, environ: Optional[Dict[str, str]] = None) -> None:
        self.root, self.program = Path(root), program
        self.extra = extra or (lambda: {})
        self.identities = identities or (lambda: {"env": {}, "netonly": None, "mark": ""})
        self.path = path
        self.bridge_factory = bridge_factory
        self.environ = environ
        self.lock = threading.Lock()
        self.cycle = threading.Lock()
        self.bridge: Any = None
        self.state, self.why, self.version = "stopped", "", ""
        self.started_at = self.ready_at = 0.0
        self.starts = 0
        self.given = ""
        self.outdated = False

    # --- what a page reads ---------------------------------------------------------------------------------------------

    def status(self) -> Dict[str, Any]:
        with self.lock:
            if self.state == "ready" and (self.bridge is None or not self.bridge.alive()):
                self.state, self.why = "failed", "Copilot CLI ended"
            out: Dict[str, Any] = {"state": self.state, "why": self.why, "version": self.version, "way": "cli", "starts": self.starts, "adopted": False,
                                   "unguarded": int(getattr(self.bridge, "ext_refused", 0) or 0) if self.bridge is not None else 0}  # chats whose harness extension asked to load and was refused
            if self.started_at:
                out["seconds"] = round((self.ready_at or time.monotonic()) - self.started_at, 1)
        return out

    def alive(self) -> bool:
        with self.lock:
            return self.bridge is not None and self.bridge.alive()

    # --- start and stop ------------------------------------------------------------------------------------------------

    def _env(self) -> Dict[str, str]:
        base = dict(os.environ if self.environ is None else self.environ)
        env = {key: value for key, value in base.items() if not key.startswith("VSCODE_IPC") and key != "ELECTRON_RUN_AS_NODE"}
        env.update(dict(self.extra() or {}))
        if self.path is not None:
            try:
                fresh = [item for item in str(self.path() or "").split(os.pathsep) if item]
            except Exception:  # noqa: BLE001 - the child still starts with the PATH it has
                fresh = []
            have = [item for item in env.get("PATH", "").split(os.pathsep) if item]
            env["PATH"] = os.pathsep.join(have + [item for item in fresh if item not in have])
        env.update(self._held().get("env") or {})
        providers = acp.providers_path(base)
        return acp.child_env(env, acpbridge.home_of(self.root), providers if acp.providers_state(providers).get("found") else None)

    def _held(self) -> Dict[str, Any]:
        try:
            return dict(self.identities() or {})
        except Exception:  # noqa: BLE001 - identities that cannot be read are none
            return {}

    def _mark(self) -> str:
        return agenthost.env_mark(dict(self.extra() or {})) + ":" + str(self._held().get("mark") or "")

    def start(self) -> Dict[str, Any]:
        with self.cycle:
            with self.lock:
                if self.state == "ready" and self.bridge is not None and self.bridge.alive():
                    return self.status_locked()
            return self._start()

    def status_locked(self) -> Dict[str, Any]:
        return {"state": self.state, "why": self.why, "version": self.version, "way": "cli"}

    def _start(self) -> Dict[str, Any]:
        if self._held().get("netonly"):
            with self.lock:
                self.state, self.why = "failed", "a Windows account cannot be held on the CLI way"
            return self.status()
        with self.lock:
            self.state, self.why, self.started_at, self.ready_at = "starting", "", time.monotonic(), 0.0
            self.starts += 1
            self.given, self.outdated = self._mark(), False
        bridge = self.bridge_factory(self.root, self.program, self._env())
        try:
            bridge.start()
        except Exception as error:  # noqa: BLE001 - any failure to start is the state the Enter page shows
            try:
                bridge.close()
            except Exception:  # noqa: BLE001
                pass
            with self.lock:
                self.state, self.why = "failed", f"{type(error).__name__}: {error}"[:300]
            return self.status()
        with self.lock:
            self.bridge, self.state, self.version, self.ready_at = bridge, "ready", str(getattr(bridge, "version", "") or ""), time.monotonic()
        return self.status()

    def wait_ready(self, timeout: Optional[float] = None) -> "CliHost":
        """Start is synchronous on this way: ready, or `ahp.NotReady` with the reason."""
        with self.lock:
            state, why = self.state, self.why
        if state != "ready":
            raise ahp.NotReady("cli-failed" if state == "failed" else "starting", why)
        return self

    def connect(self) -> ahp.Connection:
        with self.lock:
            bridge = self.bridge
        if bridge is None or not bridge.alive():
            raise ahp.NotReady("cli-failed", "Copilot CLI is not running")
        return bridge.connect()

    def stop(self) -> None:
        with self.cycle:
            self._stop()

    def _stop(self) -> None:
        with self.lock:
            bridge, self.bridge = self.bridge, None
            self.state, self.why = "stopped", ""
        if bridge is not None:
            bridge.close()

    def restart(self) -> Dict[str, Any]:
        with self.cycle:
            self._stop()
            return self._start()

    def outdate(self) -> None:
        with self.lock:
            self.outdated = True

    def stale(self, kept: Optional[Callable[[Callable[[], str]], str]] = None) -> bool:
        """Copilot CLI runs with other variables than the board gives now (Local's settings or the identities changed): only a restart gives it the new ones."""
        with self.lock:
            if self.state != "ready":
                return False
            if self.outdated:
                return True
            given = self.given
        return given != (kept(self._mark) if kept is not None else self._mark())


def host_for(root: Path, program: str) -> CliHost:
    """The CLI host `vslink` makes, with the same environment as the board's agent host would get."""
    return CliHost(root, program, extra=lambda: {**launchenv.extra(root), agenthost.BOARD_VAR: agenthost.board_mark(root)}, identities=lambda: conn_core.host_identities(root),
                   path=shortcmd.fresh_path)
