"""Network drives as connections (Windows server pack `winserver`).

A drive is a connection of the person's own of type `netdrive`, kept in `.harness/.env` with the other connections (never in the company pack, git or Export):
`HARNESS_CONNECTION_<NAME>_SYSTEM`, `_SHARE` (`\\\\server\\share\\folder`, what the label follows), `_LETTER` (the letter it was saved with), `_FOLDER` (the same folder as
the server sees it), `_ENV`, `_ABOUT`, and the identity `_ACCOUNT`, `_PASSWORD`. The name is `<system>-<env>-files`, the second of a system and environment `-2`.

Which letter a drive has now is read from Windows each time (`core.winnet`): the label follows the shared folder, not the letter. A letter that points to another
folder now is not that drive. What the board and the host's session did with a drive (connected, refused, no answer) is kept in `.harness/runtime/drives.json`, never a secret.

The board's agent host may run in a Windows sign-in session of its own (`_apart`), and the letters of a session are seen in that session only. Nothing outside can connect a drive in it: the helper
(`host_line`) does it when the host starts. So a Connect the person presses for a drive that session lacks is noted (`asked`), which makes the running host stale (`host_mark`): the board restarts it once
no chat works, and the helper then connects the DEV and IST drives, and the QAT and PROD ones the person connected and this computer still has.

The pack is off by default and does something on Windows only (`active`). A drive already saved is judged by the gate whether the pack is on or not.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from . import connhosts, messages, pace, procenv, winnet
from .paths import utc_now

TYPE = "netdrive"
PACK = "winserver"
STATE = Path(".harness") / "runtime" / "drives.json"
AUTO_ENVS = ("dev", "ist")  # connected by the board and the host's session by themselves; QAT and PROD never
CONNECT_SECONDS = 10.0
TEST_SECONDS = 15.0
LOOK_SECONDS = 10.0  # how long the test waits for the folder to open, after the server let the account in
ENVS = ("dev", "ist", "qat", "prod")  # an environment outside these (a `.env` written by hand) is judged as PROD by the gate, and the page asks for a choice
SYSTEM_MAX = 24  # the longest system name: `<system>-<env>-files-NN` must stay a name of the connections (`connections.ALIAS`, 41 characters)
STARTING_SECONDS = 60.0  # how long a new session of the agent host is given to say what it has, before the page asks for Connect
_LOCK = threading.Lock()


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, **values)


def norm(path: str) -> str:
    """A shared folder as one key: `\\\\srv\\e$\\feeds` (lower case, backslashes, no slash at the end). "" when it is none."""
    return winnet.unc(path).lower()


def server_of(path: str) -> str:
    return winnet.server_of(path)


def folder_guess(remote: str) -> str:
    """The folder on the server when the share's name says it (`\\\\srv\\e$\\Feeds` -> `E:\\Feeds`); "" when it does not (a share's name hides its folder)."""
    parts = [part for part in str(remote or "").replace("/", "\\").split("\\") if part]
    if len(parts) >= 2 and re.fullmatch(r"[A-Za-z]\$", parts[1]):
        return parts[1][0].upper() + ":\\" + "\\".join(parts[2:])
    return ""


def active(root: Path) -> bool:
    """The pack is on and this computer has drive letters (Windows, or the lab's fake)."""
    try:
        from . import toolpacks

        return PACK in toolpacks.active(root) and winnet.backend() is not None
    except Exception:  # noqa: BLE001 - a pack list that cannot be read: no drives are looked for
        return False


def saved(root: Path) -> Dict[str, Dict[str, Any]]:
    """The drives the person saved: `{name: {system, env, share, letter, folder, about, key}}` (no identity). Read whether the pack is on or not: the gate needs them."""
    from . import connections

    out: Dict[str, Dict[str, Any]] = {}
    for alias, server in connections.own_connections(connections.read_env(root), {}).items():
        if str(server.get("type") or "") == TYPE and norm(str(server.get("share") or "")):
            out[alias] = {"alias": alias, "system": str(server.get("system") or ""), "env": str(server.get("env") or "").lower(), "share": winnet.unc(str(server.get("share"))),
                          "key": norm(str(server.get("share"))), "letter": winnet.letter_of(str(server.get("letter") or "")), "folder": str(server.get("folder") or ""), "about": str(server.get("about") or "")}
    return out


def identity(root: Path, alias: str) -> Dict[str, str]:
    from . import connections

    env = connections.read_env(root)
    return {field: env[connections.env_key(alias, field)] for field in ("account", "password") if env.get(connections.env_key(alias, field))}


def letter_now(drive: Dict[str, Any], letters: Dict[str, Dict[str, Any]]) -> Tuple[str, bool]:
    """The letter that points to this drive's folder now, and whether it is connected: the saved letter first. ("", False): none."""
    hits = [letter for letter, item in letters.items() if norm(item.get("remote", "")) == drive["key"]]
    if not hits:
        return "", False
    letter = drive["letter"] if drive["letter"] in hits else sorted(hits)[0]
    return letter, bool(letters[letter].get("connected"))


def name_for(root: Path, system: str, env: str, keep: str = "") -> str:
    """`<system>-<env>-files`, then `-2`, `-3` for the next drive of the same system and environment. `keep`: the drive being edited keeps its own name when it still fits."""
    from . import connections

    base = re.sub(r"[^a-z0-9-]+", "-", f"{system}-{env}-files".lower()).strip("-")
    taken = set(connections.listed(root)) - {keep}
    if keep and re.fullmatch(re.escape(base) + r"(?:-\d+)?", keep):
        return keep
    if base not in taken:
        return base
    number = 2
    while f"{base}-{number}" in taken:
        number += 1
    return f"{base}-{number}"


# --- what was done, kept for the page ----------------------------------------------------------------------------------------------------------------------------

def records(root: Path) -> Dict[str, Any]:
    """`{where: {name: {state, why, at}}}`. The file is the harness's own, yet a person may edit it: any part of a wrong shape counts as empty."""
    try:
        data = json.loads((root / STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    out: Dict[str, Any] = {}
    for where, items in data.items():
        if isinstance(where, str) and isinstance(items, dict):
            out[where] = {name: {key: value for key, value in item.items() if isinstance(value, (str, list))} for name, item in items.items() if isinstance(name, str) and isinstance(item, dict)}
    return out


def _change(root: Path, change: Callable[[Dict[str, Any]], Any]) -> None:
    """Change the file of `records`. A helper: a file that cannot be written stops nothing."""
    try:
        with _LOCK:
            data = records(root)
            change(data)
            path = root / STATE
            path.parent.mkdir(parents=True, exist_ok=True)
            temp = path.with_suffix(f".{os.getpid()}.tmp")
            temp.write_text(json.dumps(data, indent=1), encoding="utf-8")
            os.replace(temp, path)
    except OSError:
        pass


def record(root: Path, where: str, alias: str, state: str, why: str = "") -> None:
    """Keep what a connect did (`where`: board, host or as). A helper: it never stops the work."""
    _change(root, lambda data: data.setdefault(where, {}).update({alias: {"state": state, "why": str(why)[:200], "at": utc_now()}}))


def note_start(root: Path, where: str) -> None:
    """A new session (the host's) begins: what the one before it saw does not count for it."""
    def change(data: Dict[str, Any]) -> None:
        kept = data.setdefault(where, {})
        kept.pop("_seen", None)
        kept["_start"] = {"at": utc_now()}

    _change(root, change)


def note_seen(root: Path, where: str, letters: List[str], shares: Optional[List[str]] = None) -> None:
    """The letters a session (the host's) had after it connected, and the folders they point to: `harness drives check` and the page say whether the board's chats see them."""
    seen: Dict[str, Any] = {"letters": sorted(letters), "at": utc_now()}
    if shares is not None:
        seen["shares"] = sorted(shares)
    _change(root, lambda data: data.setdefault(where, {}).update(_seen=seen))


def refused(root: Path, alias: str) -> bool:
    """The password was refused at the last try, on the board or in the host's session: it is not tried again by itself, so the account is not locked."""
    data = records(root)
    return any(((data.get(where) or {}).get(alias) or {}).get("state") == "denied" for where in ("board", "host", "as"))


def put_away(kept: Dict[str, Any], alias: str) -> bool:
    """The person disconnected this drive on the board: nothing connects it by itself until they press Connect (or connect it in Windows)."""
    return ((kept.get("board") or {}).get(alias) or {}).get("state") == "off"


def forget_refusal(root: Path, alias: str) -> None:
    """A new sign-in was saved, or a drive the person had disconnected is there again: what was kept about the drive is gone."""
    _change(root, lambda data: [(data.get(where) or {}).pop(alias, None) for where in ("board", "host", "as")])


def _let_in(root: Path, alias: str) -> None:
    """The board's session got through with the saved password: a refusal kept for it is gone, in every session. What else the host's session met (no answer, another account) is still true there."""
    _change(root, lambda data: [data[where].pop(alias) for where in ("board", "host", "as") if ((data.get(where) or {}).get(alias) or {}).get("state") == "denied"])


# --- the sign-in session of the board's agent host ---------------------------------------------------------------------------------------------------------------

def _apart(root: Path) -> bool:
    """The board's agent host runs in a Windows sign-in session of its own (a Windows account is planned for it, and this is Windows). Else it is in the person's session, where a letter is one for both."""
    from . import netonly

    return netonly.available() and bool(apart(root))


def _age(at: str) -> float:
    """Seconds since a time of `utc_now`; a time that cannot be read is long ago."""
    try:
        return (datetime.now(timezone.utc) - datetime.fromisoformat(at)).total_seconds()
    except (TypeError, ValueError):
        return float("inf")


def _host_has(kept: Dict[str, Any], alias: str, drive: Dict[str, Any]) -> bool:
    """The host's session of now has this drive: its helper saw the folder on a letter, or connected it since that session began."""
    host = kept.get("host") or {}
    seen, start, own = host.get("_seen") or {}, str((host.get("_start") or {}).get("at") or ""), host.get(alias) or {}
    shares = seen.get("shares")
    if drive["key"] in shares if isinstance(shares, list) else drive["letter"] in (seen.get("letters") or []):  # no `shares`: noted by an older harness
        return True
    return bool(start) and own.get("state") == "ok" and str(own.get("at") or "") >= start


def host_lacks(root: Path, kept: Dict[str, Any], alias: str, drive: Dict[str, Any], apart: Optional[bool] = None) -> str:
    """Why the agent in the board's chats does not have a drive this computer has. "": it has it, or there is one session for both. "wait": the host gets it at its next start, which the board does by itself
    once no chat works. "away" (that session reaches the server with another account, or was refused), "hostfail" (its connect failed). "press": nothing brings it there until the person presses Connect."""
    host = kept.get("host") or {}
    start, own = str((host.get("_start") or {}).get("at") or ""), host.get(alias) or {}
    if not (_apart(root) if apart is None else apart) or _host_has(kept, alias, drive) or not identity(root, alias).get("password"):  # no sign-in saved: the helper cannot connect it (`nosignin`)
        return ""
    if str(((kept.get("asked") or {}).get(alias) or {}).get("at") or "") > start or (start and "_seen" not in host and _age(start) < pace.scaled(STARTING_SECONDS, root)):
        return "wait"
    if str(own.get("at") or "") < start:  # what a session before this one met
        own = {}
    if own.get("state") in ("other-account", "denied", "noaccess"):
        return "away"
    if own.get("state") in ("down", "failed", "taken"):
        return "hostfail"
    return "wait" if drive["env"] in AUTO_ENVS and not own else "press"  # a DEV or IST drive that session was never asked for was saved after it began: the saved sign-in alone makes the host stale


def ask_host(root: Path, alias: str) -> bool:
    """The person wants this drive, and this computer has it. When the host's session is another one and lacks it, note that (`host_mark` moves, so the board restarts the host once no chat works). True: noted."""
    from . import treewatch

    drive, net = saved(root).get(alias), winnet.backend()
    if not drive or net is None or not identity(root, alias).get("password") or not _apart(root) or _host_has(records(root), alias, drive) or not letter_now(drive, net.letters())[1]:
        return False
    _change(root, lambda data: data.setdefault("asked", {}).update({alias: {"at": utc_now()}}))
    treewatch.poke(root)
    return True


def _unask(root: Path, aliases: List[str]) -> None:
    from . import treewatch

    if any(alias in (records(root).get("asked") or {}) for alias in aliases):
        _change(root, lambda data: [data.get("asked", {}).pop(alias, None) for alias in aliases])
        treewatch.poke(root)


def host_mark(root: Path) -> Dict[str, str]:
    """`{name: when}` of the drives the person asked for since: part of the mark the running host is compared with. Only a press (Connect, Disconnect) moves it, never a drive that drops by itself."""
    drives = saved(root)
    return {alias: str(item.get("at") or "") for alias, item in sorted((records(root).get("asked") or {}).items()) if alias in drives}


def _asked_here(root: Path, net: Any = None) -> List[str]:
    """The QAT and PROD drives the person connected and this computer still has: the host's session gets these too. They never connect by themselves: after a new sign-in to Windows they are gone here, and so there."""
    drives = saved(root)
    asked = [alias for alias in records(root).get("asked") or {} if alias in drives and drives[alias]["env"] not in AUTO_ENVS]
    net = (net or winnet.backend()) if asked else None
    letters = net.letters() if net is not None else {}
    return [alias for alias in asked if letter_now(drives[alias], letters)[1]]


def notes(root: Path, alias: str) -> Dict[str, Any]:
    """What is kept about a drive (the last connect of each place), for `notes_back`."""
    return {where: items[alias] for where, items in records(root).items() if alias in items}


def notes_back(root: Path, alias: str, old: str, kept: Dict[str, Any]) -> None:
    """Undo of a save: the drive is `old` again (it was `alias`, or is new when `old` is empty), with what was kept about it then: a refused password stays refused."""
    try:
        with _LOCK:
            data = records(root)
            for items in data.values():
                items.pop(alias, None)
            for where, item in kept.items():
                data.setdefault(where, {})[old] = item
            (root / STATE).parent.mkdir(parents=True, exist_ok=True)
            (root / STATE).write_text(json.dumps(data, indent=1), encoding="utf-8")
    except OSError:
        pass


def move_records(root: Path, old: str, alias: str) -> None:
    """A drive got another name with the same sign-in: what is kept about it goes with it."""
    if old == alias:
        return
    try:
        with _LOCK:
            data = records(root)
            for items in data.values():
                if old in items:
                    items[alias] = items.pop(old)
            (root / STATE).parent.mkdir(parents=True, exist_ok=True)
            (root / STATE).write_text(json.dumps(data, indent=1), encoding="utf-8")
    except OSError:
        pass


# --- connecting -------------------------------------------------------------------------------------------------------------------------------------------------

def connect(root: Path, alias: str, where: str = "board", net: Any = None, seconds: Optional[float] = None, letters: Optional[Dict[str, Dict[str, Any]]] = None) -> str:
    """Put a saved drive on its letter in this logon session, with its own account. One word back: ok, already, taken (the letter points elsewhere: left alone), nosignin,
    denied, other-account, down, noaccess, failed, none. What happened is kept (`record`). The password is read here and goes to Windows only."""
    net = net or winnet.backend()
    seconds = pace.scaled(CONNECT_SECONDS, root) if seconds is None else seconds
    drive = saved(root).get(alias)
    if net is None or not drive:
        return "none"
    letters = net.letters() if letters is None else letters
    letter, connected = letter_now(drive, letters)
    if letter and connected:
        record(root, where, alias, "ok")
        return "already"
    held = letters.get(drive["letter"])
    if not drive["letter"] or (held and norm(held.get("remote", "")) != drive["key"]):
        record(root, where, alias, "taken", drive["letter"])
        return "taken"
    sign = identity(root, alias)
    if not sign.get("account") or not sign.get("password"):
        record(root, where, alias, "nosignin")
        return "nosignin"
    if held:  # remembered on this letter and not connected: Windows refuses a new connection on it (85) until the old one is taken away
        net.cancel(drive["letter"])
    code = net.connect(drive["letter"], drive["share"], sign["account"], sign["password"], seconds)
    said = winnet.word(code)
    record(root, where, alias, said, "" if code in (winnet.OK, winnet.TIMEOUT) else f"Windows error {code}")
    if said == "ok":
        _let_in(root, alias) if where == "board" else None
        record(root, where, alias, "ok")
    return said


def join(root: Path, alias: str) -> str:
    """The person presses Connect: the drive is connected on this computer, and the agent in the board's chats gets it too (`ask_host`). The word of `connect`."""
    said = connect(root, alias, "board")
    if said in ("ok", "already"):
        ask_host(root, alias)
    return said


def connect_many(root: Path, where: str, aliases: Optional[List[str]] = None, net: Any = None, seconds: Optional[float] = None, also: Sequence[str] = ()) -> Dict[str, str]:
    """Connect the DEV and IST drives that have a saved sign-in and are not connected (`aliases`: only these). Never a QAT or PROD drive but those of `also`, never one whose password was refused,
    never another drive of a server that refused a password in this round, never a letter in use for another folder, never a drive the person disconnected. `{name: word}`."""
    net = net or winnet.backend()
    if net is None:
        return {}
    out: Dict[str, str] = {}
    letters = net.letters()
    every = saved(root)
    kept = records(root)
    stopped: set = {(server_of(drive["share"]), identity(root, alias).get("account", "").lower()) for alias, drive in every.items() if refused(root, alias)}  # a refused password: the other drives of that server with that account wait too, so the account is not locked
    for alias, drive in every.items():
        if aliases is not None and alias not in aliases:
            continue
        if (drive["env"] not in AUTO_ENVS and alias not in also) or put_away(kept, alias):
            continue
        sign = identity(root, alias)
        if not sign.get("account") or not sign.get("password"):
            continue
        server = (server_of(drive["share"]), sign["account"].lower())
        if refused(root, alias) or server in stopped:
            out[alias] = "skipped"
            if where == "host" and not refused(root, alias):
                record(root, where, alias, "failed", say("drives.why.twin"))
            continue
        said = connect(root, alias, where, net, seconds, letters)
        out[alias] = said
        if said == "denied":
            stopped.add(server)
        if said in ("ok",):
            letters = net.letters()
    return out


def disconnect(root: Path, letter: str, share: str, net: Any = None) -> str:
    """Take a drive off this computer in Windows (as `net use Y: /delete`), never by force. Only when the letter still points to the folder the page showed (`share`). One word: ok (also when it was
    gone already), busy (a file on it is open), moved, down, failed, none. A saved drive is then left alone by every start until the person connects it again (`put_away`)."""
    net = net or winnet.backend()
    letter = winnet.letter_of(letter)
    if net is None or not letter or not norm(share):
        return "none"
    remote, _connected = net.remote(letter)
    if remote and norm(remote) != norm(share):
        return "moved"
    code = net.cancel(letter, True) if remote else winnet.OK
    if code not in (winnet.OK, winnet.NOT_CONNECTED):
        return winnet.word(code)
    for alias, drive in saved(root).items():
        if drive["key"] == norm(share) and not refused(root, alias):  # a refused password stays noted: it is not tried by itself either
            record(root, "board", alias, "off")
            _unask(root, [alias])
    return "ok"


def holder(root: Path, share: str, net: Any = None) -> str:
    """What already has this folder on this computer: its letter, or the name of a saved drive that is on no letter now. "": nothing has it."""
    net = net or winnet.backend()
    letters = net.letters() if net is not None else {}
    return next((letter for letter, item in sorted(letters.items()) if norm(item.get("remote", "")) == norm(share)), "") or next((alias for alias, drive in saved(root).items() if drive["key"] == norm(share)), "")


def free_letters(root: Path, net: Any = None) -> List[str]:
    """The letters for a new drive: nothing of Windows uses them, and no saved drive waits for one."""
    net = net or winnet.backend()
    held = {drive["letter"] for drive in saved(root).values()}
    return [letter for letter in net.free() if letter not in held] if net is not None else []


def autoconnect(root: Path) -> Optional[threading.Thread]:
    """At the board's start: `connect_many` in the background (a daemon thread, each connect with its time limit). Nothing waits for it; a failure is only written down. None when the pack is off."""
    if not active(root) or not saved(root):
        return None

    def run() -> None:
        try:
            here = _asked_here(root)
            _unask(root, [alias for alias in records(root).get("asked") or {} if (saved(root).get(alias) or {}).get("env") not in AUTO_ENVS and alias not in here])  # a new sign-in to Windows: QAT and PROD wait for the person again
            connect_many(root, "board")
        except Exception:  # noqa: BLE001 - a helper: the board goes on
            pass

    thread = threading.Thread(target=run, name="harness-drives-start", daemon=True)
    thread.start()
    return thread


def attach(root: Path, where: str, only: Optional[List[str]] = None, account: str = "", limit: float = 30.0, also: Sequence[str] = ()) -> Dict[str, str]:
    """In the session this process runs in (the board's host, a `harness as` command): connect the saved DEV and IST drives, only those of `only` (letters) and `account` when given, and the drives
    named in `also`. Ends within `limit` seconds whatever Windows does. Notes which letters the session has after it (`note_seen`)."""
    net = winnet.backend()
    if net is None:
        return {}
    if where == "host":
        note_start(root, where)
    wanted = None
    if only or account:
        wanted = [alias for alias, drive in saved(root).items() if (not only or drive["letter"] in [winnet.letter_of(one) for one in only])
                  and (not account or identity(root, alias).get("account", "").lower() == account.lower())]
    started, limit = time.monotonic(), pace.scaled(limit, root)
    out = connect_many(root, where, wanted, net, max(1.0, min(pace.scaled(CONNECT_SECONDS, root), limit / max(1, len(wanted if wanted is not None else saved(root))))), also)
    if time.monotonic() - started < limit:
        try:
            letters = net.letters()
            note_seen(root, where, list(letters), [norm(item.get("remote", "")) for item in letters.values() if item.get("connected")])
        except Exception:  # noqa: BLE001
            pass
    return out


def helper_line(root: Path, where: str, letters: Optional[List[str]] = None, account: str = "", also: Sequence[str] = ()) -> str:
    """The command that runs `attach` in a new logon session (cmd syntax). No password in it: the helper reads `.harness/.env` itself."""
    words = [sys.executable, str(root / ".harness" / "engine" / "cli.py"), "drives", "attach", "--session", where]
    for letter in letters or []:
        words += ["--letter", letter]
    if account:
        words += ["--account", account]
    for alias in also:
        words += ["--also", alias]
    return subprocess.list2cmdline(words)


def host_line(root: Path) -> str:
    """What the board's agent host runs before itself, in its own session, when it is started with a Windows account (`netonly`): the helper for the saved DEV and IST drives and the
    QAT and PROD ones the person connected (`_asked_here`). It also notes what that session has, so it runs when any drive has a sign-in. "" when none has, or the pack is off: the host then starts as before."""
    if not active(root):
        return ""
    if not any(identity(root, alias).get("password") for alias in saved(root)):
        return ""
    return helper_line(root, "host", also=_asked_here(root))


def named_letters(root: Path, line: str) -> List[str]:
    """The saved drives a command line names (a letter or `\\\\server\\share`), as their letters."""
    found: List[str] = []
    text = str(line or "")
    for drive in saved(root).values():
        letter = drive["letter"]
        named = bool(letter) and re.search(r"(?<![\w$.-])" + re.escape(letter[0]) + r":(?![\w])", text, re.IGNORECASE)
        if named or drive["key"] in text.replace("/", "\\").lower():
            found.append(letter)
    return [one for one in dict.fromkeys(found) if one]


def as_prefix(root: Path, line: str, account: str) -> str:
    """`harness as`: when the command names a saved drive of the same account, the helper runs before it in the same session (`... & `). "" otherwise."""
    if not active(root) or not account:
        return ""
    letters = [letter for letter in named_letters(root, line) if any(drive["letter"] == letter and identity(root, alias).get("account", "").lower() == account.lower()
                                                                       for alias, drive in saved(root).items())]
    return helper_line(root, "as", letters, account) + " >nul 2>&1 & " if letters else ""


def apart(root: Path) -> str:
    """The connection whose Windows account the board's agent host is started with, so its chats run in a sign-in session of their own and do not see the person's drives. "": they run in the person's session."""
    from . import connections

    try:
        return str(connections.state(root).get("primary") or "")
    except Exception:  # noqa: BLE001 - a helper of the page's words
        return ""


def on_letter(share: str, net: Any = None) -> str:
    """The letter this folder is connected on now; "" when it is on none, or remembered and not connected."""
    net = net or winnet.backend()
    letters = net.letters() if net is not None else {}
    return next((letter for letter, item in sorted(letters.items()) if item.get("connected") and norm(item.get("remote", "")) == norm(share)), "")


# --- the test before Save ---------------------------------------------------------------------------------------------------------------------------------------

OPEN_VAR = "HARNESS_DRIVE_OPEN"  # the folder `drives attach --open` opens: in a variable, so no character of a name is read by the shell
_ANSWER = re.compile(r"harness-drive-code (-?\d+) ([01])")


def _open(net: Any, remote: str, account: str, password: str) -> Tuple[int, bool]:
    """Connect with no letter, open the folder once, let go: (Windows' code, the folder was what did not open in time)."""
    code = net.connect("", remote, account, password, pace.scaled(TEST_SECONDS))
    slow = False
    if code == winnet.OK:
        code = net.look(remote, pace.scaled(LOOK_SECONDS))
        slow = code == winnet.TIMEOUT
        net.cancel(remote)
    return code, slow


def open_text() -> str:
    """`harness drives attach --open`, in a sign-in session of its own (`_open_apart`): opens the folder of `OPEN_VAR` with the account of the session. Prints Windows' code, nothing else."""
    net, remote = winnet.backend(), winnet.unc(procenv.getenv(OPEN_VAR) or "")
    if net is None or not remote:
        return ""
    code, slow = _open(net, remote, "", "")
    return f"harness-drive-code {code} {int(slow)}"


def _open_apart(root: Path, net: Any, remote: str, sign: Dict[str, str]) -> Optional[Tuple[int, bool]]:
    """The same test in a sign-in session of the account's own, as the board's chats have one: Windows allows one account per server in each session, so the drive the person has stays as it is.
    None when the session could not be started or said nothing: the caller then reports the conflict. The password goes to Windows only, the folder in a variable."""
    line = subprocess.list2cmdline([sys.executable, str(Path(__file__).resolve().parents[1] / "cli.py"), "drives", "attach", "--open"])
    code, text = net.apart(sign["account"], sign["password"], line, root, {OPEN_VAR: remote}, pace.scaled(TEST_SECONDS + LOOK_SECONDS, root))
    if code is None and text.startswith("no answer"):
        return winnet.TIMEOUT, False
    found = _ANSWER.search(text or "")
    return (int(found.group(1)), found.group(2) == "1") if found else None


def _conflict(net: Any, remote: str, account: str) -> str:
    """1219 in words: the account Windows uses for this server, the letters that hold it, and what to do on the page."""
    server = server_of(remote)
    held = [letter for letter, item in sorted(net.letters().items()) if item.get("connected") and server_of(item.get("remote", "")) == server]
    used = next((one for one in (net.user(letter) for letter in held) if one), "")
    if not held or used.lower() == account.lower():
        return say("drives.test.other.none", server=server)
    return say("drives.test.other" if used else "drives.test.other.who", server=server, account=used, letters=", ".join(held))


def passed_words(root: Path, found: Dict[str, Any], env: str) -> str:
    """What a passed test says when Windows keeps another account for the drive (`keeps`): who reaches it with which account. "" when there is one account only."""
    keeps = found.get("keeps")
    if found.get("state") != "ok" or not keeps:
        return ""
    chats = env in AUTO_ENVS and bool(apart(root))
    return say("drives.test.apart.chats" if chats else "drives.test.apart", account=found.get("who", ""), kept=keeps.get("account") or say("drives.test.apart.who"), letter=keeps.get("letter", ""))


def test(root: Path, share: str, sign: Dict[str, str], net: Any = None) -> Dict[str, Any]:
    """Connect to the folder with this account and password, with no letter, open it once, then let go. `{state, why, who, seconds}`: state ok, denied, down, failed. An account that is let in and
    may not open the folder does not pass (`wall`: the password is right, another one does not help). A server that holds another account in this session (1219): when this very folder is connected now, the account is tested in a session of its own (`_open_apart`) and the drive stays as it is (`keeps`: its letter and account);
    for a folder that is not connected the conflict is the answer, with the letters and the account that hold the server: it could not be connected here."""
    net = net or winnet.backend()
    started = time.time()
    if net is None:
        return {"state": "failed", "why": say("drives.test.nowindows"), "who": "", "seconds": 0}
    remote = winnet.unc(share)
    if not remote:
        return {"state": "failed", "why": say("drives.test.share"), "who": "", "seconds": 0}
    if not sign.get("account") or not sign.get("password"):
        return {"state": "denied", "why": "no-identity", "who": "", "seconds": 0}
    code, slow = _open(net, remote, sign["account"], sign["password"])
    keeps: Dict[str, str] = {}
    letter = on_letter(remote, net) if winnet.word(code) == "other-account" else ""
    if letter:
        tried = _open_apart(root, net, remote, sign)
        if tried is not None:
            code, slow = tried
            keeps = {"letter": letter, "account": net.user(letter)}
    said = winnet.word(code)
    seconds = round(time.time() - started, 1)
    if said == "noaccess":
        disk = re.fullmatch(r"\\\\[^\\]+\\([A-Za-z]\$)(?:\\.*)?", remote)
        why = say("drives.test.wall.disk", disk=disk.group(1), server=server_of(remote)) if disk else say("drives.test.wall")
        return {"state": "failed", "why": why, "who": "", "seconds": seconds, "code": code, "wall": True}
    if slow:
        return {"state": "down", "why": say("drives.test.slow", server=server_of(remote), seconds=int(pace.scaled(LOOK_SECONDS))), "who": "", "seconds": seconds, "code": code, "timeout": int(pace.scaled(LOOK_SECONDS))}
    if said == "ok":
        return {"state": "ok", "why": "", "who": sign["account"], "seconds": seconds, **({"keeps": keeps} if keeps else {})}
    if said == "other-account":
        return {"state": "denied", "why": _conflict(net, remote, sign["account"]), "who": "", "seconds": seconds, "code": code, "other": True}
    if said == "denied":
        return {"state": "denied", "why": say("drives.test.denied"), "who": "", "seconds": seconds, "code": code}
    if said == "down":
        return {"state": "down", "why": say("drives.test.down", server=server_of(remote)), "who": "", "seconds": seconds, "code": code, **({"timeout": int(pace.scaled(TEST_SECONDS))} if code == winnet.TIMEOUT else {})}
    return {"state": "failed", "why": say("drives.test.failed", code=code), "who": "", "seconds": seconds, "code": code}


def save(root: Path, alias: str, own: Dict[str, Any], given: Dict[str, str], old: str = "", kept: bool = False) -> str:
    """Keep a drive, with the machinery of the other connections (`connections.save`). `given` may be empty: a drive Windows has connected needs no sign-in here. `old`: the name it had (an edit): it
    is taken away first. `kept`: the sign-in is the one kept before and was not tested again, so what is known about it stays (a refused password stays refused). The name it was kept as."""
    from . import connections

    away = bool(old) and put_away(records(root), old)
    dropped = bool(old) and not given.get("password") and bool(identity(root, old))  # the person took the sign-in out of the form
    if old and (old != alias or dropped) and old in saved(root):
        connections.forget(root, old)
    if old == alias and old in saved(root):
        connections.edit(root, alias, own, given)
    else:
        connections.save(root, alias, given, own)
    if kept:
        move_records(root, old, alias)
        return alias
    forget_refusal(root, alias)
    if away:  # an edit does not bring back a drive the person disconnected
        record(root, "board", alias, "off")
    return alias


def may_open(root: Path, name: str) -> Optional[str]:
    """For `task allow` (the card's Open, `harness task allow --conn`): "" when `name` is a saved drive that may be opened for a task (DEV, IST), the reason when it may not (QAT, PROD: their writes are
    refused), None when it is no drive."""
    drive = saved(root).get(name)
    if drive is None:
        return None
    return "" if drive["env"] in AUTO_ENVS else say("gate.drive.noopen", alias=name, env=drive["env"].upper() or "-")  # an environment outside the four is not opened either


# --- what the page shows ----------------------------------------------------------------------------------------------------------------------------------------

_DNS: Dict[str, Tuple[float, Tuple[str, List[str]]]] = {}


def _address(net: Any, server: str) -> Tuple[str, List[str]]:
    """The full name and the addresses of a server, kept 10 minutes: the page asks often, and DNS can be slow."""
    held = _DNS.get(server)
    if held and time.time() - held[0] < 600:
        return held[1]
    try:
        found = net.address(server, 2.0)
    except Exception:  # noqa: BLE001
        found = ("", [])
    _DNS[server] = (time.time(), found)
    return found


def _system_of(alias: str, env: str) -> str:
    return re.sub(r"[-_]?" + re.escape(env) + r"$", "", alias) if env and alias.lower().endswith(env) else alias


def same_server(root: Path, net: Any, server: str) -> Optional[Dict[str, str]]:
    """2b: a connection of the list whose server has the same address as the drive's (DNS): `{from, system, env, host}`. A suggestion the person checks. None when none."""
    from . import connections

    _full, mine = _address(net, server)
    if not mine:
        return None
    for alias, item in connections.listed(root).items():
        host = str(item.get("host") or "").split(",")[0].split(":")[0].strip()
        if not host or str(item.get("type") or "") == TYPE:
            continue
        _name, theirs = _address(net, host)
        if set(mine) & set(theirs) or any(connhosts.same(server, connhosts.bare(other)[0]) for other in connhosts.written(item)):
            env = str(item.get("env") or "")
            return {"from": alias, "system": _system_of(alias, env), "env": env if env in ("dev", "ist", "qat", "prod") else "", "host": host}
    return None


def signins(root: Path) -> List[Dict[str, str]]:
    """The saved sign-ins of other connections a drive may use ("same as ..."): a Windows account (`DOMAIN\\id`) with its password kept. Name, account and server only (the page offers the one of the same server first)."""
    from . import connections

    env = connections.read_env(root)
    out = []
    for alias, item in connections.listed(root).items():
        account = env.get(connections.env_key(alias, "account"), "")
        if "\\" in account and env.get(connections.env_key(alias, "password")):
            host = server_of(str(item.get("share") or "")) if str(item.get("type") or "") == TYPE else str(item.get("host") or "").split(",")[0].split(":")[0].split("\\")[0].strip().lower()
            out.append({"alias": alias, "account": account, "server": host})
    return out


def _ready(root: Path, alias: str, drive: Dict[str, Any], used: str, chats: str) -> Tuple[str, str, str]:
    """`_state` of a drive that is connected. `used`: the account Windows reads for it; `chats`: `apart`. Said only when the board's chats have a session of their own: there a drive needs a saved
    sign-in (what they do not have yet is said by `host_lacks` before); a QAT or PROD drive with none is not asked for."""
    sign = identity(root, alias)
    mine = used or sign.get("account", "")
    if chats and drive["env"] not in AUTO_ENVS and not sign.get("password"):  # with no sign-in saved the chats never get a QAT or PROD drive, and need not: nothing to ask for
        return "working", say("drives.st.ready.nochats", account=mine or "-"), ""
    if chats and not sign.get("password"):
        return "waits", say("drives.st.nosignin.chats", alias=chats), "signin"
    if chats and used and used.lower() != sign.get("account", "").lower():
        return "working", say("drives.st.ready.two", account=used, chats=sign.get("account", "-")), ""
    return "working", say("drives.st.ready", account=mine) if mine else say("drives.st.ready.plain"), ""


def _state(root: Path, alias: str, drive: Dict[str, Any], letters: Dict[str, Dict[str, Any]], kept: Dict[str, Any], used: str = "", chats: str = "") -> Tuple[str, str, str]:
    """(dot, the words of its hover, the one button) of a saved drive. `used`, `chats`: see `_ready`."""
    if drive["env"] not in ENVS:
        return "failed", say("drives.st.noenv", env=drive["env"] or "-"), "setup"
    letter, connected = letter_now(drive, letters)
    board = (kept.get("board") or {}).get(alias) or {}
    host = (kept.get("host") or {}).get(alias) or {}
    if refused(root, alias):
        return "failed", say("drives.st.denied"), "signin"
    if letter and connected:
        lack = host_lacks(root, kept, alias, drive)  # the board's chats have a sign-in session of their own: what they reach, as the helper of their host found
        if lack == "away":
            return "failed", say("drives.st.away", server=server_of(drive["share"])), "signin"
        if lack == "hostfail":
            return "paused", say("drives.st.hostfail", why=host.get("why") or host.get("state")), "connect"
        if lack == "wait":
            return "paused", say("drives.st.hostwait"), ""
        if lack == "press":
            return "paused", say("drives.st.hostpress"), "connect"
        return _ready(root, alias, drive, used, chats)
    held = letters.get(drive["letter"])
    if not identity(root, alias).get("password") and not (held and norm(held.get("remote", "")) != drive["key"]):
        return "paused", say("drives.st.nosignin"), "signin"
    if put_away(kept, alias):
        return "paused", say("drives.st.off"), "connect"
    if held and norm(held.get("remote", "")) != drive["key"]:
        return "failed", say("drives.st.taken", letter=drive["letter"], other=held.get("remote", "")), ""
    if drive["env"] not in AUTO_ENVS:
        return "paused", say("drives.st.notauto"), "connect"
    if board.get("state") == "down":
        return "paused", say("drives.st.down"), "connect"
    if board.get("state") == "other-account":
        return "failed", say("drives.st.other", server=server_of(drive["share"])), "signin"
    return "paused", say("drives.st.notconn"), "connect"


def view(root: Path) -> Dict[str, Any]:
    """The Windows network drives of the Connections page: `{on, apart, rows, signins, taken, free}` (`apart`: see `apart`; `free`: the letters a new drive may take; a row's `host`: the board's chats hold it in a Windows sign-in
    session of their own, so a disconnect here does not reach them before their host starts again). `on` false: the pack is off or this is not Windows, and the block is not drawn. Never a password."""
    if not active(root):
        return {"on": False, "rows": []}
    net = winnet.backend()
    letters = net.letters()
    drives = saved(root)
    kept = records(root)
    rows: List[Dict[str, Any]] = []
    shown: set = set()
    chats = apart(root)
    theirs = _host_letters(kept) if chats else []
    for alias, drive in drives.items():
        letter, connected = letter_now(drive, letters)
        if letter and connected and put_away(kept, alias):  # the person connected it again in Windows
            forget_refusal(root, alias)
            if drive["env"] in AUTO_ENVS:
                ask_host(root, alias)  # the host's session was not given it while it was put away
            kept = records(root)
        dot, tip, button = _state(root, alias, drive, letters, kept, _user(net, letter) if letter and connected else "", chats)
        if drive["env"] not in ENVS:
            letter = letter or ""
        server = server_of(drive["share"])
        full, _addresses = _address(net, server)
        guess = same_server(root, net, server)
        rows.append({"key": alias, "also": (guess or {}).get("host", ""), "alias": alias, "letter": letter, "connected": connected, "saved_letter": drive["letter"], "system": drive["system"], "env": drive["env"], "server": server,
                     "full": full or server, "share": drive["share"], "folder": drive["folder"], "about": drive["about"], "account": identity(root, alias).get("account", ""), "host": (letter or drive["letter"]) in theirs,
                     "kept": bool(identity(root, alias).get("password")), "refused": refused(root, alias), "dot": dot, "tip": tip, "button": button})
        if letter:
            shown.add(letter)
    for letter, item in sorted(letters.items()):
        if letter in shown:
            continue
        remote = item.get("remote", "")
        server = server_of(remote)
        full, _addresses = _address(net, server)
        was = next((alias for alias, drive in drives.items() if drive["letter"] == letter), "")
        guess = same_server(root, net, server)
        rows.append({"key": letter, "also": (guess or {}).get("host", ""), "alias": "", "letter": letter, "connected": bool(item.get("connected")), "system": "", "env": "", "server": server, "full": full or server, "share": winnet.unc(remote) or remote,
                     "folder": folder_guess(remote), "about": "", "account": "", "kept": False, "host": letter in theirs, "dot": "", "tip": say("drives.st.moved", letter=letter, name=was) if was else say("drives.st.unset"),
                     "button": "setup", "guess": guess})
    order = {"dev": 0, "ist": 1, "qat": 2, "prod": 3}
    for row in rows:
        row["env_ok"] = row["env"] in ENVS
    rows.sort(key=lambda row: (row["letter"] == "", row["letter"] or "~", order.get(row["env"], 9)))
    return {"on": True, "apart": chats, "rows": rows, "signins": signins(root), "taken": sorted(_all_names(root)), "systems": sorted(_systems(root)), "system_max": SYSTEM_MAX, "free": free_letters(root, net)}


def _user(net: Any, letter: str) -> str:
    try:
        return str(net.user(letter) or "")
    except Exception:  # noqa: BLE001 - only a word of the page
        return ""


def _host_letters(kept: Dict[str, Any]) -> List[str]:
    """The letters the board's agent host had in its own Windows sign-in session (`apart`), noted by its helper."""
    return [one for one in ((kept.get("host") or {}).get("_seen") or {}).get("letters") or [] if isinstance(one, str)]


def _all_names(root: Path) -> List[str]:
    from . import connections

    return list(connections.listed(root))


def _systems(root: Path) -> List[str]:
    """The systems the connections name (the start of their names), for the chips of the System box."""
    from . import connections

    out = set()
    for alias, item in connections.listed(root).items():
        env = str(item.get("env") or "")
        if str(item.get("type")) == TYPE:
            out.add(str(item.get("system") or ""))
        elif env in ("dev", "ist", "qat", "prod"):
            out.add(_system_of(alias, env))
    return [one for one in out if one]


# --- what the agent is told -------------------------------------------------------------------------------------------------------------------------------------

def example(drive: Dict[str, Any], letter: str) -> str:
    """One path written both ways: `Y:\\in\\a.csv` is `E:\\Feeds\\in\\a.csv` on app-dev-01."""
    if not drive["folder"]:
        return ""
    folder = drive["folder"].rstrip("\\") + "\\"
    return say("drives.example", letter=(letter or drive["letter"] or "?:"), folder=folder, server=server_of(drive["share"]))


_NOW = "drives.now."  # + connected, notconn, nosignin, denied, other, away, hostfail, wait, press (and .both)
BOARD_VAR = "HARNESS_BOARD_HOST"  # set in the board's own agent host (`agenthost.BOARD_VAR`): a process with it runs in the board's chats


def _letters(letters: Optional[Dict[str, Dict[str, Any]]]) -> Dict[str, Dict[str, Any]]:
    if letters is not None:
        return letters
    net = winnet.backend()
    try:
        return net.letters() if net is not None else {}
    except Exception:  # noqa: BLE001 - no letter is read: none is named
        return {}


def status(root: Path, alias: str, drive: Dict[str, Any], letters: Dict[str, Dict[str, Any]]) -> Tuple[str, str]:
    """For the agent: the letter it has now ("" when none) and one word of its state: connected, notconn, nosignin (not connected here and no sign-in is saved), denied (the password was refused), other (another account is used for
    that server). Never a letter that does not point to it now."""
    letter, connected = letter_now(drive, letters)
    kept = records(root)
    states = [((kept.get(where) or {}).get(alias) or {}).get("state") for where in ("board", "host", "as")]
    if refused(root, alias):
        return letter, "denied"
    if "other-account" in states and not connected:
        return letter, "other"
    if letter and connected:
        away = host_lacks(root, kept, alias, drive)
        if away:  # the board's chats cannot reach it, as the page says
            return letter, away if procenv.environ().get(BOARD_VAR) else away + ".both"  # in the board's chat: that answer; elsewhere both, in one sentence
        if drive["env"] in AUTO_ENVS and not identity(root, alias).get("password") and not procenv.environ().get(BOARD_VAR) and apart(root):
            return letter, "nosignin.both"
        return letter, "connected"
    if procenv.environ().get(BOARD_VAR) and host_lacks(root, kept, alias, drive) == "wait":  # a command in the board's chat sees the letters of that session: the drive comes with the host's next start
        return letter, "wait"
    return letter, "notconn" if identity(root, alias).get("password") else "nosignin"


def details(root: Path, alias: str, letters: Optional[Dict[str, Dict[str, Any]]] = None) -> str:
    """The details of one drive for the agent, once: letter, server, system, environment, its state, both spellings of its root and one example."""
    drive = saved(root).get(alias)
    if not drive:
        return ""
    letter, state = status(root, alias, drive, _letters(letters))
    line = say("drives.details" if drive["folder"] else "drives.details.nofolder", alias=alias, letter=letter or "-", server=server_of(drive["share"]), system=drive["system"] or "-", env=drive["env"].upper() or "-",
               share=drive["share"], folder=drive["folder"] or "-", about=(" (" + drive["about"] + ")") if drive["about"] else "") + " " + say(_NOW + state)
    more = example(drive, letter)
    rule = say("drives.rule.write" if drive["env"] in AUTO_ENVS else "drives.rule.read")
    return line + (" " + more if more else "") + " " + rule


def find_fields(root: Path, drive: Dict[str, Any], letters: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, str]:
    """What `harness connections find` shows of a drive: the letter it has now, server, folder, and its state in words."""
    letter, state = status(root, drive["alias"], drive, _letters(letters))
    return {"letter": letter, "server": server_of(drive["share"]), "folder": drive["folder"], "share": drive["share"], "state": say(_NOW + state)}


# --- which drive a path is, for the gate (cheap: no process, no network) ----------------------------------------------------------------------------------------

_ADDRESS = re.compile(r"^[\d.]+$|^\[?[0-9a-f:]+\]?$|:")


def same_name(one: str, other: str) -> bool:
    """Two server names are the same server for the gate: the same name, or the same first label (`app-prod-01.corp.example.invalid` is `app-prod-01`). No DNS: the hook asks no network.
    An IP address is only itself: it is not tied to a name (a limit; such a path is held by the rule of shared folders)."""
    one, other = one.lower().rstrip("."), other.lower().rstrip(".")
    if one == other:
        return True
    if _ADDRESS.search(one) or _ADDRESS.search(other):
        return False
    return one.split(".", 1)[0] == other.split(".", 1)[0]


def _parts(path: str) -> List[str]:
    """The names of a path as Windows reads them: no empty names and no `.`, dots and spaces at the end of a name dropped (`Prod.` is `Prod`), lower case."""
    out = []
    for part in str(path).replace("/", "\\").split("\\"):
        if part not in (".", ".."):
            part = part.rstrip(". ")
        if part and part != ".":
            out.append(part.lower())
    return out


def _walk(parts: List[str], floor: int) -> Optional[List[str]]:
    """`..` goes one name up. None when it would go above the first `floor` names (the share, or the folder a letter points to): such a path is no saved drive."""
    out: List[str] = []
    for part in parts:
        if part == "..":
            if len(out) <= floor:
                return None
            out.pop()
            continue
        out.append(part)
    return out


def full(name: str, net: Any = None) -> Optional[Tuple[str, bool]]:
    """(review 2) The one full path the gate compares: `(\\\\server\\share\\a\\b, relative)` in lower case, a letter replaced by the folder it points to now, `.` and `..` read, double slashes and the dots and spaces at the end of a name dropped. `relative`: a path from the drive's current folder
    (`Y:a.txt`, a bare `Y:`), which may be anywhere in it. None: no shared folder, a letter that cannot be read, or a `..` above the share or the letter's folder."""
    text = str(name or "").strip().replace("/", "\\")
    if re.fullmatch(r"[A-Za-z]", text):
        text += ":\\"  # a letter alone is the drive
    if text.startswith("\\\\"):
        parts = _parts(text[2:])
        rest = _walk(parts[2:], 0) if len(parts) >= 2 and ".." not in parts[:2] else None
        return None if rest is None else ("\\\\" + "\\".join(parts[:2] + rest), False)
    hit = re.match(r"^([A-Za-z]):(.*)$", text)
    if not hit:
        return None
    net = net or winnet.backend()
    if net is None:
        return None
    try:
        remote, _connected = net.remote(hit.group(1).upper() + ":")
    except Exception:  # noqa: BLE001 - a letter that cannot be read is no saved drive: the gate holds it
        return None
    base = _parts(winnet.unc(remote)[2:]) if winnet.unc(remote) else []
    if len(base) < 2:
        return None
    rest, walked = hit.group(2), _walk(base + _parts(hit.group(2)), len(base))
    return None if walked is None else ("\\\\" + "\\".join(walked), not rest.startswith("\\"))


def _holds(folder: str, path: str) -> bool:
    """The folder (a full path or a saved key) is the path or holds it; the server compared by `same_name`."""
    one, two = _parts(folder[2:]), _parts(path[2:])
    if len(one) < 2 or len(two) < len(one) or not same_name(one[0], two[0]):
        return False
    return one[1:] == two[1:len(one)]


def which(root: Path, name: str, drives: Optional[Dict[str, Dict[str, Any]]] = None, net: Any = None) -> Optional[Dict[str, Any]]:
    """The saved drive a name of the gate is in: the longest saved folder that holds its full path (`full`). None: no saved folder holds it (a folder above or beside every saved
    one is no saved drive). A path from a drive's current folder is placed at the letter's folder."""
    drives = saved(root) if drives is None else drives
    if not drives:
        return None
    found = full(name, net)
    if found is None:
        return None
    fits = [drive for drive in drives.values() if _holds(drive["key"], found[0])]
    return max(fits, key=lambda drive: len(_parts(drive["key"][2:]))) if fits else None


def whole(root: Path, name: str, net: Any = None) -> bool:
    """(review 2) The path is a saved folder itself, everything in one (`Y:\\*`), or a folder above one: a delete, a move away or a mirror there takes the whole drive. A path
    from a drive's current folder counts (it may be the drive's own folder)."""
    text = str(name or "").strip().replace("/", "\\")
    star = re.sub(r"\\\*(?:\.\*)?$", "\\\\", text)
    found = full(star, net)
    if found is None:
        return False
    if found[1]:
        return bool(re.match(r"^[A-Za-z]:(?:\*(?:\.\*)?)?$", text))  # a bare `Y:` or `Y:*`; `Y:a.txt` is one file
    return any(_holds(found[0], drive["key"]) for drive in saved(root).values())


# --- `harness drives check`: a read-only look, for the person on the Windows computer ---------------------------------------------------------------------------

def check_text(root: Path) -> str:
    """What this computer has, in plain words: each network drive letter, where it points, whether it is connected, the account Windows reads for it, which saved drive it is;
    then what the board's agent host session had after its helper ran. Never a password. Changes nothing."""
    net = winnet.backend()
    lines = [say("drives.check.head", on=say("drives.check.on") if active(root) else say("drives.check.off"))]
    if net is None:
        lines.append(say("drives.check.nowin"))
        return "\n".join(lines)
    letters = net.letters()
    drives = saved(root)
    if not letters:
        lines.append(say("drives.check.none"))
    for letter, item in sorted(letters.items()):
        try:
            account = net.user(letter)
        except Exception:  # noqa: BLE001
            account = ""
        mine = next((alias for alias, drive in drives.items() if drive["key"] == norm(item["remote"])), "")
        lines.append(say("drives.check.letter", letter=letter, remote=item["remote"], state=say("drives.check.connected" if item.get("connected") else "drives.check.remembered"),
                         account=account or say("drives.check.noaccount"), name=mine or "-"))
    for alias, drive in drives.items():
        if not letter_now(drive, letters)[0]:
            lines.append(say("drives.check.missing", name=alias, share=drive["share"], letter=drive["letter"] or "-"))
    kept = records(root)
    seen = (kept.get("host") or {}).get("_seen")
    if seen:
        lines.append(say("drives.check.host", at=seen.get("at", "-"), letters=", ".join(seen.get("letters") or []) or "-"))
    else:
        lines.append(say("drives.check.nohost"))
    for where in ("board", "host", "as"):
        for alias, item in sorted((kept.get(where) or {}).items()):
            if alias != "_seen":
                lines.append(say("drives.check.done", where=where, name=alias, state=item.get("state", "-"), why=item.get("why") or "", at=item.get("at", "-")))
    return "\n".join(lines)
