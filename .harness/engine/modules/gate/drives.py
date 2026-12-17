"""The gate for the network drives the person saved (smars-beta, Windows server pack). Layer 1 of the gate (the three layers: `tests/gate_fence/README.md`): it gives facts, and decides only a short
closed list of whole lines with literal paths (`judge`). Any other line that names a saved drive is "not sure": the checker judges it part by part with the same table, or, with no checker,
it is a card (refused when it names a drive of QAT or PROD).

  DEV, IST   a read passes; a write or a script run from it passes when the task opened the drive, else a card (with Open <drive> for this task)
  QAT, PROD  a read passes; anything else is refused, with no card (a drive of QAT or PROD cannot be opened)
  not saved  a read passes; anything else is a card, each time
  The whole drive, or its whole saved folder, deleted or mirrored: a card, even when opened.

A path is placed by `netdrives.which` (a letter by where it points now; a path that leaves the share or the letter's folder by `..` is no saved drive). The reads of files on drives in one hook
call share one time limit (LIMIT); a server that did not answer is not asked again in that call, and the answer is then "not sure".
"""

from __future__ import annotations

import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core import messages, netdrives, winnet

from . import terminal

LIMIT = 4.0  # seconds, for every read of a file on a drive in one hook call
MAX_BYTES = 200 * 1024
NEST = 3  # how deep the scripts a script on a drive starts on a drive are read
_SCRIPT = re.compile(r"""(?:(?<![\w$.-])[A-Za-z]:|//[\w.$?@-]+/)[^\s'"`;|&<>()]*?\.(?:ps1|psm1|cmd|bat|py|sh|vbs|js)\b""", re.IGNORECASE)
_PATH = re.compile(r"""(?:\\\\|//)[^\s'"`;|&<>(),]+|(?<![\w$.{}/\\-])[A-Za-z]:(?![\w-]*://)[^\s'"`;|&<>(),]*""")
_LONG = ((re.compile(r"(?:\\\\|//)[?.][\\/]unc[\\/]", re.IGNORECASE), "\\\\\\\\"), (re.compile(r"(?:\\\\|//)[?.][\\/](?=[a-z]:)", re.IGNORECASE), ""))
WRITE_WORDS = re.compile(r"(?<![\w-])(?:set-content|add-content|clear-content|out-file|copy-item|move-item|remove-item|rename-item|new-item|expand-archive|export-csv|tee-object|del|erase|rm|"
                         r"rmdir|rd|mkdir|md|move|copy|xcopy|robocopy|ren|icacls|takeown|sc|ac|ni|ri|mi|cpi|mv|cp)(?![\w-])|>", re.IGNORECASE)  # the checker's floor on PROD: a word that writes


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, **values)


# --- facts ----------------------------------------------------------------------------------------------------------------------------------------------------------

_CALL: Dict[str, Any] = {"end": 0.0, "down": set(), "bodies": {}}
_KINDS: Dict[str, bool] = {}


def begin() -> None:
    """A new hook call: one time limit for its reads of drives, no server known as down, nothing read yet."""
    _CALL.update(end=time.monotonic() + LIMIT, down=set(), bodies={})


def long_form(text: str) -> str:
    """`\\\\?\\UNC\\srv\\x` is `\\\\srv\\x`, `\\\\?\\Y:\\x` is `Y:\\x`."""
    for regex, put in _LONG:
        text = regex.sub(put, text)
    return text


def remote(path: str) -> bool:
    """Is this path on a shared folder of another computer: `\\\\server\\share...`, or a letter Windows says is one (the lab's fake off Windows)? A letter that cannot be read counts as one."""
    text = str(path or "").replace("\\", "/")
    if re.match(r"^//[^/]+/", text):
        return True
    hit = re.match(r"^([A-Za-z]):", text)
    if not hit:
        return False
    key = winnet.lab_key() + hit.group(1).lower()
    if key not in _KINDS:
        _KINDS[key] = terminal.drive_type(hit.group(1)) not in (2, 3, 6)
    return _KINDS[key]


def place(root: Path, path: str, drives: Dict[str, Dict[str, Any]]) -> Tuple[str, Optional[Dict[str, Any]]]:
    """`("local", None)`, `("share", None)` (a shared folder no saved drive holds) or `("drive", drive)`."""
    if not remote(path):
        return "local", None
    drive = netdrives.which(root, path, drives, winnet.backend()) if drives else None
    return ("drive", drive) if drive else ("share", None)


def named(root: Path, text: str) -> List[Tuple[str, str]]:
    """The saved drives the paths in a text are in, as `(name, ENV)` (`checker.reached` adds them to the connections a text names). Never raises."""
    try:
        text = long_form(str(text or ""))
        paths = _PATH.findall(text) if ("\\\\" in text or "//" in text or ":" in text) else []
        drives = netdrives.saved(root) if paths else {}
        found = [place(root, path, drives)[1] for path in paths] if drives else []
        return list(dict.fromkeys((drive["alias"], drive["env"].upper() or "PROD") for drive in found if drive))
    except Exception:  # noqa: BLE001 - what cannot be read names no drive (the rule of shared folders still holds the line)
        return []


def body(path: str) -> Optional[str]:
    """The text of a file on a drive, within what is left of the call's time limit (in a thread: a server that does not answer holds the call, never the hook). None: no time left, its
    server did not answer before in this call, too big, a program (binary) or not readable. Each file is read once in a call."""
    key = winnet.lab_key() + str(path).replace("\\", "/").lower()
    if key in _CALL["bodies"]:
        return _CALL["bodies"][key]
    if not _CALL["end"]:
        begin()
    found = netdrives.full(path)
    server = found[0][2:].split("\\")[0] if found else str(path)
    left = _CALL["end"] - time.monotonic()
    if server in _CALL["down"] or left <= 0:
        return None
    net = winnet.backend()
    box: List[Optional[str]] = []

    def go() -> None:
        try:
            if net is not None:
                data = net.read(str(path).replace("/", "\\"), MAX_BYTES + 1)
            else:
                with open(str(path), "rb") as handle:
                    data = handle.read(MAX_BYTES + 1)
            box.append(None if len(data) > MAX_BYTES or b"\0" in data[:8000] else data.decode("utf-8", errors="replace"))
        except OSError:
            box.append(None)

    thread = threading.Thread(target=go, name="harness-drive-read", daemon=True)
    thread.start()
    thread.join(left)
    if not box:
        _CALL["down"].add(server)
    _CALL["bodies"][key] = box[0] if box else None
    return _CALL["bodies"][key]


def spot(path: str, base: str = "") -> str:
    """The path as a file on a drive, when it is one: the path itself, or a relative path inside a base folder on a drive (`cd Y:\\; .\\x.ps1`). "" when it is not on a drive."""
    if not path:
        return ""
    if remote(path):
        return path
    if re.match(r"^(?:[A-Za-z]:|[\\/~$])", path) or not base or not remote(base):
        return ""
    rest = path.replace("/", "\\")
    return base.rstrip("\\/") + "\\" + (rest[2:] if rest.startswith(".\\") else rest)


def tree(path: str) -> Tuple[List[Tuple[str, str]], str]:
    """A script on a drive and the scripts on drives it starts, NEST deep: `([(path, text)], unread)`. `unread`: the first that could not be read, or one deeper than NEST."""
    out: List[Tuple[str, str]] = []
    seen = set()
    todo = [(path, 0)]
    while todo:
        one, depth = todo.pop(0)
        key = one.replace("\\", "/").lower()
        if key in seen:
            continue
        seen.add(key)
        text = body(one) if depth <= NEST else None
        if text is None:
            return out, one
        out.append((one, text))
        todo += [(found, depth + 1) for found in dict.fromkeys(_SCRIPT.findall(text.replace("\\", "/"))) if remote(found)]
    return out, ""


# --- layer 1: the closed list -----------------------------------------------------------------------------------------------------------------------------------
# A line is one statement with literal words: no variable, group, pipe, redirect, list or `..`. A read program, or one of the forms below with only the options listed.

READS = frozenset("dir get-childitem get-content test-path select-string findstr type".split())
FORMS = {  # program: (its positional words, options that take a value (=word), switches, what is done to each word)
    "set-content": ("to value", "-path=to -value=value -encoding=enc", "-nonewline -force", {"to": "write"}),
    "copy-item": ("from to", "-path=from -destination=to", "-recurse -force -container", {"from": "read", "to": "write"}),
    "move-item": ("from to", "-path=from -destination=to", "-force", {"from": "gone", "to": "write"}),
    "remove-item": ("from", "-path=from", "-recurse -force", {"from": "gone"}),
    "new-item": ("to", "-path=to -itemtype=kind -value=value", "-force", {"to": "write"}),
    "robocopy": ("from to", "", "/e /s /z /np /nfl /ndl /njh /njs /xo /mir /purge", {"from": "read", "to": "write"}),
    "powershell": ("", "-executionpolicy=policy -file=run", "-noprofile -noninteractive -nologo", {"run": "run"}),
}
_TOKEN = re.compile(r"""'[^']*'|"[^"]*"|[^\s'"]+""")
_NOT_PLAIN = re.compile(r"""[;|&<>(){}\[\]@`,%\n\r]|\$(?![\\/])|\.\.""")
RANK = {"pass": 0, "unsure": 1, "card": 2, "refuse": 3}


def steps(command: str) -> Optional[List[Tuple[str, str]]]:
    """The paths of a line on the closed list with what is done to each (`read`, `write`, `gone`, `run`); None when the line is no such form."""
    if _NOT_PLAIN.search(command):
        return None
    words = [word[1:-1] if word[:1] in "'\"" else word for word in _TOKEN.findall(command.strip())]
    verb = re.sub(r"\.exe$", "", words[0].lower()) if words else ""
    verb = "powershell" if verb == "pwsh" else verb
    if verb in READS:
        return [("read", word) for word in words[1:] if _PATH.fullmatch(word)]
    if verb not in FORMS:
        return None
    order, valued, switches, roles = FORMS[verb]
    names = dict(pair.split("=") for pair in valued.split())
    slots: Dict[str, str] = {}
    at, mirror = 1, False
    while at < len(words):
        word, low = words[at], words[at].lower()
        if low in switches.split() or (verb == "robocopy" and re.fullmatch(r"/(?:r|w|mt):\d+", low)):
            mirror = mirror or low in ("/mir", "/purge")
        elif low.startswith("-") or (verb == "robocopy" and low.startswith("/")):
            name, colon, _rest = low.partition(":")
            if name not in names or names[name] in slots or (not colon and at + 1 >= len(words)):
                return None
            at += 0 if colon else 1
            slots[names[name]] = word[len(name) + 1:] if colon else words[at]
        else:
            free = [slot for slot in order.split() if slot not in slots]
            if not free:
                return None
            slots[free[0]] = word
        at += 1
    if any(slot not in slots for slot in roles) or slots.get("policy", "bypass").lower() != "bypass":
        return None
    return [("gone" if mirror and slot == "to" else kind, slots[slot]) for slot, kind in roles.items()]


def judge(command: str, root: Path, task: Optional[Dict[str, Any]], cwd: str = "") -> Optional[Dict[str, Any]]:
    """None when the line names no saved drive (the other rules judge it as before). Else `{verdict, why, drives, offers, locked}`: `pass`, `card`, `refuse` (layer 1 is sure) or
    `unsure` (the checker judges it part by part). `locked`: the first drive of QAT or PROD the line names (with no checker, a line the gate is not sure of is refused there)."""
    text = long_form(command or "")
    paths = _PATH.findall(text)
    drives = netdrives.saved(root) if paths else {}
    found = [drive for path in paths for _where, drive in [place(root, path, drives)] if drive] if drives else []
    if not found:
        return None
    aliases = list(dict.fromkeys(drive["alias"] for drive in found))
    locked = next((drive for drive in found if drive["env"] not in ("dev", "ist")), None)
    done = steps(text)
    if done is None:
        return {"verdict": "unsure", "why": "", "drives": aliases, "offers": [], "locked": locked, "whole": False}
    places = [(kind, path, *place(root, path, drives)) for kind, path in done]
    from_drive = any(kind == "read" and where == "drive" for kind, _path, where, _drive in places)
    worst, why, offers, whole = "pass", "", [], False
    for kind, path, where, drive in places:
        if kind == "read" or (where == "local" and kind == "write" and from_drive and _in_workspace(path, root, cwd)):  # a copy from a drive into the workspace: the other rules judge the file
            continue
        if drive is None or (kind == "run" and drive["env"] in ("dev", "ist")):  # this computer, a folder no saved drive holds, a script (the checker reads it)
            got, said = "unsure", ""
        elif drive["env"] not in ("dev", "ist"):
            got, said = "refuse", say("gate.drive.refused.script" if kind == "run" else "gate.drive.refused", alias=drive["alias"], env=drive["env"].upper())
        elif kind == "gone" and netdrives.whole(root, path):
            got, said, whole = "card", say("gate.drive.whole", alias=drive["alias"]), True
        elif task and _opened(task, drive):
            got, said = "pass", ""
        else:
            got, said = "card", say("gate.drive.closed", alias=drive["alias"])
            offers.append({"system": drive["alias"], "env": drive["env"], "scope": "all"})
        if RANK[got] > RANK[worst]:
            worst, why = got, said
    return {"verdict": worst, "why": why, "drives": aliases, "offers": offers if worst == "card" else [], "locked": locked, "whole": whole and worst == "card"}


def _in_workspace(path: str, root: Path, cwd: str) -> bool:
    """A local path inside the workspace, read from the terminal's folder (never one on a drive). A lettered path counts only on Windows, where it is a path of this computer."""
    from . import plainread

    if remote(cwd) or (re.match(r"^[A-Za-z]:", path) and os.name != "nt"):
        return False
    return plainread._inside(path.replace("\\", "/") if os.name != "nt" else path, Path(os.path.realpath(root)), os.path.realpath(cwd or str(root)))  # noqa: SLF001 - the gate's one test of "inside the workspace"


def _opened(task: Dict[str, Any], drive: Dict[str, Any]) -> bool:
    from .handler import _conn_opened  # noqa: PLC0415 - one reading of what the person opened

    return _conn_opened(task, drive["alias"], drive["env"])


def may_open(root: Path, name: str) -> Optional[str]:
    """For `task allow`: see `netdrives.may_open`."""
    return netdrives.may_open(root, name)


# --- what the agent is told, once per chat ----------------------------------------------------------------------------------------------------------------------


def reached(root: Path, text: str, prompt: bool = False) -> List[str]:
    """The saved drives a prompt or a command names: by a path in one, and in a prompt also by its name or its server. Only where the pack is on."""
    if not text or not netdrives.active(root):
        return []
    out = [name for name, _env in named(root, text)]
    for alias, drive in netdrives.saved(root).items() if prompt else ():
        server, lower = netdrives.server_of(drive["share"]), text.lower()
        if re.search(r"(?<![\w-])" + re.escape(alias) + r"(?![\w-])", lower) or (server and re.search(r"(?<![\w.-])" + re.escape(server) + r"(?![\w-])", lower)):
            out.append(alias)
    return list(dict.fromkeys(out))


def told(root: Path, text: str, already: List[str], prompt: bool = False) -> str:
    """The details of each drive `text` names that this chat has not been told of (`already` grows), as one block; "" when none."""
    try:
        fresh = [alias for alias in reached(root, text, prompt) if alias not in already]
        if not fresh:
            return ""
        net = winnet.backend()
        letters = net.letters() if net is not None else None
        already.extend(fresh)
        return say("drives.told", lines="\n".join("- " + netdrives.details(root, alias, letters) for alias in fresh))
    except Exception:  # noqa: BLE001 - help only
        return ""
