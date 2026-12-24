"""Can the agent reach each environment from VS Code? (1.7.9)

The identity a system needs (Windows authentication, a password in the environment) is on the VS Code process, not on the board's. So the board cannot
probe for it; the hooks can, because VS Code starts them and they inherit its identity. Two ways in, both cheap:

  - at the start of a chat (SessionStart) the hook starts the pack's probes in a process of its own and returns at once: the chat does not wait. A probe
    that answered well in the last FRESH_MINUTES is not run again; a VS Code started again with another identity is probed by its first chat anyway
    when the last answer was not good;
  - after a call of a listed system (PostToolUse) the hook reads what the terminal printed: the pack's `needs.denied` pattern means the identity is wrong,
    a command that ended with 0 and printed no word of a failure means the way in works. No process is started for it.

The state is `.harness/runtime/state/reach.json`: `{"<system>:<env>": {state, at, why, who, source}}`. `state`: ok, denied (the identity is not let in: the
launch sentence helps), failed (the server did not answer: down, or this computer is off its network; a new identity would not help), unknown.
`why` is a word the page turns into its own sentence: `identity`, `other-identity`, `no-answer`, `exit-<n>`. `who` is what the pack's `expect` pattern captured (its first group), or empty: the board shows only what the
company asked it to show. Never a password, never the probe's whole output. `said` (1.7.38): the first line the probe printed when nothing answered (`no-answer`), so a person can see why; a probe that got no answer is run once more first.

Only a run that is meant to keep an answer writes this file: the board's own check, the hook and `tools reach --probe`. `harness doctor` reports and writes nothing here: the board runs it in a child with the PATH of a new terminal, and what it found
there must not replace what the board found in VS Code's environment (C12 N2).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import clip, procenv
from . import systems as outside
from .paths import utc_now

FILE = Path(".harness") / "runtime" / "state" / "reach.json"
FRESH_MINUTES = 30
OK, DENIED, FAILED, UNKNOWN = "ok", "denied", "failed", "unknown"
RETRY_PAUSE = 1.0  # seconds before a probe that got no answer is run once more (1.7.38): one lost packet is not "the server does not answer"


def path(root: Path) -> Path:
    return root / FILE


def read(root: Path) -> Dict[str, Dict[str, Any]]:
    try:
        found = json.loads(path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


_NOTING = threading.Lock()  # (hook concurrency) the board judges calls of several sessions in threads of one process: `note_call` reads the file, changes one line and writes it under this lock, so two calls that end together both keep their line


def _write(root: Path, found: Dict[str, Dict[str, Any]]) -> None:
    """Put the file in place whole. The temporary file has a name of its own (hook concurrency): with the one name `reach.tmp`, two writers at once (two hooks, or two judgments in the board) could put a mixed text in place, which reads as nothing known."""
    target = path(root)
    target.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=str(target.parent), prefix="reach.", suffix=".tmp", delete=False)
    try:
        with handle:
            handle.write(json.dumps(found, indent=2, ensure_ascii=False))
        os.replace(handle.name, target)
    except BaseException:
        try:
            os.unlink(handle.name)
        except OSError:
            pass
        raise


probes = outside.probes


def failed_words(line: Dict[str, Any]) -> str:
    """Why a probe failed, in the board's words (the Enter table and the Company tab read the same): no answer, with what the probe printed when it printed something (1.7.38), or its first line / exit code."""
    from . import messages  # it reads the connections, which read this module

    if line.get("why") == "no-answer":
        said = str(line.get("said") or "")
        return messages.text("desk.reach.why.no-answer") + (" " + messages.text("desk.reach.said", said=said) if said else "")
    return messages.text("desk.reach.why.exit", why=line.get("why") or "")


def first_line(output: str, limit: int = 160) -> str:
    """The first line of a program's answer that says something."""
    for line in (output or "").splitlines():
        if line.strip():
            return clip.words(line, limit)  # between words, with an ellipsis (1.7.38)
    return ""


def _judge(needs: Dict[str, Any], code: Optional[int], output: str) -> Tuple[str, str, str]:
    """(state, why, who) of one probe's answer."""
    if needs.get("denied") and re.search(needs["denied"], output or "", re.IGNORECASE):
        return DENIED, "identity", ""
    if code is None or (needs.get("down") and re.search(needs["down"], output or "", re.IGNORECASE)):
        return FAILED, "no-answer", ""
    if code != 0:
        return FAILED, first_line(output) or f"exit-{code}", ""  # what the program said first, not just its exit code (1.7.21)
    if needs.get("expect"):
        found = re.search(needs["expect"], output or "", re.MULTILINE)  # as `connections.judge` reads it: a warning line before the answer is not another identity
        if not found:
            return DENIED, "other-identity", ""
        return OK, "", (found.group(1).strip()[:80] if found.groups() and found.group(1) else "")
    return OK, "", ""


def judged(needs: Dict[str, Any], run: Callable[[], Tuple[Optional[int], str]]) -> Dict[str, Any]:
    """One probe, as a stored line without its time: `{state, why, who, said}`. No answer is tried once more after RETRY_PAUSE; `said` is what the last try printed first (only when nothing answered)."""
    code, output = run()
    state, why, who = _judge(needs, code, output)
    if state == FAILED and why == "no-answer":
        time.sleep(RETRY_PAUSE)
        code, output = run()
        state, why, who = _judge(needs, code, output)
    line = {"state": state, "why": why[:200], "who": who}
    if state == FAILED and why == "no-answer" and first_line(output):
        line["said"] = first_line(output)
    return line


def probe_all(root: Path, listed: Dict[str, Any], run: Callable[[str], Tuple[Optional[int], str]]) -> Dict[str, Dict[str, Any]]:
    """Run every probe of every listed system and keep the answers. Run in VS Code's identity (the process the hook started)."""
    found = read(root)
    for name, system in (listed or {}).items():
        needs = system.get("needs") or {}
        for env, command in probes(system).items():
            found[f"{name}:{env}"] = {**judged(needs, lambda command=command: run(command)), "at": utc_now(), "source": "probe"}
    _write(root, found)
    return found


def fresh(root: Path, listed: Dict[str, Any], now: Optional[float] = None) -> bool:
    """Every environment of every system with a probe answered well in the last FRESH_MINUTES: no need to probe again."""
    found = read(root)
    now = time.time() if now is None else now
    keys = [f"{name}:{env}" for name, system in (listed or {}).items() for env in probes(system)]
    if not keys:
        return True
    for key in keys:
        line = found.get(key) or {}
        if line.get("state") != OK or line.get("source") != "probe":
            return False
        try:
            stamp = datetime.fromisoformat(str(line.get("at", ""))).timestamp()
        except ValueError:
            return False
        if now - stamp > FRESH_MINUTES * 60:
            return False
    return True


def recent(root: Path, keys: List[str], seconds: float = 300.0, now: Optional[float] = None) -> bool:
    """Every key has an answer, whatever it said, no older than `seconds`: the board need not check again (1.7.19)."""
    found = read(root)
    now = time.time() if now is None else now
    for key in keys:
        try:
            if now - datetime.fromisoformat(str((found.get(key) or {}).get("at", ""))).timestamp() > seconds:
                return False
        except ValueError:
            return False
    return True


def record(root: Path, key: str, state: str, why: str = "", who: str = "") -> None:
    """What a test or a sign-in on the board found out about one connection (`<alias>:<env>`), kept where the probes keep theirs (1.7.38): the rows of the Connections window and the
    Enter screen read the same place, so a connection that was signed in again does not show the old failure."""
    found = read(root)
    found[key] = {"state": state, "at": utc_now(), "why": why[:200], "who": who, "source": "test"}
    _write(root, found)


def start(root: Path, listed: Dict[str, Any]) -> bool:
    """At the start of a chat: start the probes in a process of their own and return at once. False when nothing was started (no probe, or fresh)."""
    if not any(probes(system) for system in (listed or {}).values()) or fresh(root, listed):
        return False
    cli = root / ".harness" / "engine" / "cli.py"
    flags: Dict[str, Any] = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "cwd": str(root), "close_fds": True}
    if os.name == "nt":
        flags["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0x8) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)
    else:
        flags["start_new_session"] = True
    if procenv.active():
        flags["env"] = procenv.snapshot()  # the probes run with the identity of the hook that asked, not of the board that judged for it
    subprocess.Popen([sys.executable, str(cli), "tools", "reach", "--probe"], **flags)  # noqa: S603 - our own command, no shell
    return True


ENDED_WELL = re.compile(r"<shellId: \S+ completed with exit code 0>\s*$")  # the last line the host puts under a command that ended with 0. One that ended with another code comes as PostToolUse too, and one that still runs has another line


def note_call(root: Path, system_name: str, system: Dict[str, Any], env: str, answer: str, failed: bool) -> None:
    """After a call of a listed system: what the terminal printed says whether the way in works. A denial counts, and so does no answer. It counts as ok only when
    the host says the command ended with 0 and no word any program uses for "cannot reach" is in it (`connlayers.NETWORK`: a pipe or an `; echo` hides the exit code, and a type's
    `down` may miss a wording); a line that is ok already stays (it keeps the `who` of the probe). Anything else says nothing about the way in: the line stays as it was."""
    from . import connlayers  # it reads the messages, which read this module

    needs = system.get("needs") or {}
    key = f"{system_name}:{env}"
    with _NOTING:
        found = read(root)
        line = found.get(key) or {}
        if needs.get("denied") and re.search(needs["denied"], answer or "", re.IGNORECASE):
            found[key] = {"state": DENIED, "at": utc_now(), "why": "identity", "who": "", "source": "call"}
        elif needs.get("down") and re.search(needs["down"], answer or "", re.IGNORECASE):
            found[key] = {"state": FAILED, "at": utc_now(), "why": "no-answer", "who": line.get("who", ""), "source": "call"}  # the server did not answer: no word on the identity
        elif not failed and line.get("state") != OK and ENDED_WELL.search(answer or "") and not connlayers.NETWORK.search(answer):
            found[key] = {"state": OK, "at": utc_now(), "why": "", "who": line.get("who", ""), "source": "call"}
        else:
            return
        _write(root, found)


def view(root: Path, listed: Dict[str, Any]) -> List[Dict[str, Any]]:
    """For the board: one line per system and environment that has a probe, `{system, env, state, at, why, who, source, launch}`; unknown when never seen."""
    found = read(root)
    from . import messages  # it reads the connections, which read this module

    from . import connections as conn_core

    try:
        saved = conn_core.read_env(root)
        kept = {alias for alias in conn_core.listed(root) if any(saved.get(conn_core.env_key(alias, field)) for field in conn_core.IDENTITY_FIELDS)}
    except Exception:  # noqa: BLE001 - a view must not fail for a broken list
        kept = set()
    out: List[Dict[str, Any]] = []
    for name, system in (listed or {}).items():
        launch = (system.get("needs") or {}).get("launch") or ""
        for env in probes(system):
            line = found.get(f"{name}:{env}") or {"state": UNKNOWN, "at": "", "why": "", "who": "", "source": ""}
            if line.get("state") == DENIED and line.get("why") in ("identity", "other-identity") and name in kept:
                launch = messages.text("reach.denied.saved", alias=name)  # an identity is kept here and was not accepted: starting VS Code again would change nothing
            out.append({"system": name, "env": env, **line, "launch": launch})
    return out


ORDER = ("dev", "ist", "qat", "prod")


def by_env(lines: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One line per environment, across the systems that reach it (the board shows one mark per environment): not reached when one system is not,
    not checked when one is not known yet, else reached. A system with no environment (`any`) is its own line, named by the system.
    `{env, label, state, who, launch, why, systems}`; in the order dev, ist, qat, prod, then the others."""
    merged: Dict[str, Dict[str, Any]] = {}
    for line in lines:
        key = line["env"] if line["env"] != "any" else line["system"]
        item = merged.setdefault(key, {"env": key, "label": key.upper(), "states": [], "who": [], "launch": [], "why": [], "systems": [], "parts": []})
        item["states"].append(line["state"])
        item["systems"].append(line["system"])
        item["parts"].append({"system": line["system"], "state": line["state"], "who": line.get("who", ""), "launch": line.get("launch", "") if line["state"] == DENIED else "", "why": line.get("why", ""), "at": line.get("at", "")})  # each server of this environment, for the hover
        for name in ("who", "launch", "why"):
            if line.get(name) and line[name] not in item[name] and (name == "who" or (name == "launch" and line["state"] == DENIED) or (name == "why" and line["state"] in (DENIED, FAILED))):
                item[name].append(line[name])
    out = []
    for key in sorted(merged, key=lambda env: (ORDER.index(env) if env in ORDER else len(ORDER), env)):
        item = merged[key]
        states = item.pop("states")
        state = DENIED if DENIED in states else FAILED if FAILED in states else UNKNOWN if UNKNOWN in states else OK
        out.append({**item, "state": state, "who": ", ".join(item["who"]), "launch": "; ".join(item["launch"]), "why": "; ".join(item["why"])})
    return out