"""Does Copilot stop an extension that takes too long to start, and after how many seconds? Windows and Mac.

Run in the harness folder (the one with `.harness`). Standard library only, Python 3.9+.

  python 2026-12-01-ext-limit.py [seconds ...]        default: 20 28 32 40

For each number N: a new empty probe folder in TEMP with one small extension that waits N seconds and only then reports to
Copilot (joinSession). No harness, no gate, no change to VS Code or Copilot. One new chat per N, in "Allow all" mode (no
questions), with one short message on Copilot Fusion (a few credits). Then it reads Copilot's own record of the extension
process (%USERPROFILE%\\.copilot\\logs\\process-<ms>-<pid>.log): did Copilot stop it (`startup-timeout`), and when.

The agent host: the board's, if the board is running (canvasesEnabled is put back as it was at the end); else one of its own.
"""
import json
import os
import re
import shutil
import sys
import time
import uuid
from pathlib import Path

ROOT = Path.cwd()
if not (ROOT / ".harness" / "engine" / "core" / "ahp.py").is_file():
    sys.exit("Run this in the harness folder (the one with .harness).")
sys.path.insert(0, str(ROOT / ".harness" / "engine"))
from core import agenthost, ahp  # noqa: E402

SECONDS = [float(a) for a in sys.argv[1:]] or [20.0, 28.0, 32.0, 40.0]
BASE = Path(os.environ.get("TEMP") or os.environ.get("TMPDIR") or "/tmp") / "harness-ext-limit"
COPILOT = Path(os.environ.get("COPILOT_HOME") or Path.home() / ".copilot")
EXTENSION = """import { joinSession } from "@github/copilot-sdk/extension";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
const here = path.dirname(fileURLToPath(import.meta.url));
const cfg = JSON.parse(fs.readFileSync(path.join(here, "probe.json"), "utf8"));
const note = (what) => fs.appendFileSync(cfg.log, JSON.stringify({ ...what, pid: process.pid, at: Date.now() }) + "\\n");
note({ step: "started" });
await new Promise((done) => setTimeout(done, cfg.wait * 1000));
note({ step: "joining" });
const session = await joinSession({ hooks: { onSessionStart: async () => { note({ step: "sessionStart hook" }); } } });
note({ step: "joined", session: session && session.sessionId });
"""


def short(path):
    return str(path).replace(str(Path.home()), "~")


def canvases(link):
    state = link.subscribe(ahp.ROOT_CHANNEL, 20)
    link.unsubscribe(ahp.ROOT_CHANNEL, 20)
    values = (state.get("config") or {}).get("values") if isinstance(state.get("config"), dict) else None
    return (values or {}).get("canvasesEnabled"), state


def set_canvases(link, value):
    link.dispatch(ahp.ROOT_CHANNEL, {"type": "root/configChanged", "config": {"canvasesEnabled": value}})
    time.sleep(1)
    return canvases(link)[0]


def connect():
    """(link, own host or None): the board's host when its record answers, else a new one."""
    try:
        record = agenthost.record_file(ROOT)
        info = json.loads(record.read_text(encoding="utf-8"))
        token = agenthost.token_file(ROOT).read_text(encoding="utf-8").strip()
        link = ahp.connect(ahp.Endpoint("tcp", "localhost:%s" % info["port"], info.get("pid"), "", token))
        print("agent host: the board's (version %s)" % info.get("version"))
        return link, None
    except Exception as error:  # noqa: BLE001
        print("the board's agent host does not answer (%s): starting one" % type(error).__name__)
    from core import ghauth
    host = agenthost.Host(ROOT)
    host.start()
    link = ahp.connect(host.wait_ready())
    for attempt in range(3):
        try:
            link.authenticate(ghauth.token(ghauth.find_gh(ghauth.folders_of(ROOT)), {}))
            break
        except Exception:  # noqa: BLE001  the host can take ~20 s to answer the first time
            if attempt == 2:
                raise
            time.sleep(5)
    return link, host


def launches(folder, since):
    """Copilot's process logs of extension processes from `folder`: (seconds from `since` to launch, end line, seconds launch -> end)."""
    found = []
    for path in (COPILOT / "logs").glob("process-*.log"):
        try:
            at = int(path.stem.split("-")[1]) / 1000.0
            if at < since - 2:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
        except (OSError, ValueError, IndexError):
            continue
        first = text.splitlines()[0] if text else ""
        if not first.startswith("=== launch") or str(folder) not in first.replace("/", os.sep).replace("\\", os.sep) and folder.name not in first:
            continue
        ends = re.findall(r"^=== (startup-timeout|exit [^=]*?) ===", text, re.M)
        found.append((round(at - since, 1), ends, round(path.stat().st_mtime - at, 2) if ends else None))
    return sorted(found)


def one(link, wait, model):
    folder = BASE / ("wait-%g" % wait)
    shutil.rmtree(folder, ignore_errors=True)
    ext = folder / ".github" / "extensions" / "limit-probe"
    ext.mkdir(parents=True)
    log = folder / "ext.jsonl"
    (ext / "extension.mjs").write_text(EXTENSION, encoding="utf-8")
    (ext / "probe.json").write_text(json.dumps({"wait": wait, "log": str(log)}), encoding="utf-8")
    (folder / "README.md").write_text("Probe folder of a harness check (pc-tests 2026-12-01-ext-limit). Safe to delete.\n", encoding="utf-8")
    ahp.declare_trust(link, folder, 20)
    resource = "ahp-session:/" + str(uuid.uuid4())
    link.call("createSession", {"channel": resource, "provider": ahp.LOCAL_PROVIDER, "workingDirectories": [ahp.folder_uri(folder)],
                                "config": {"isolation": "folder", "mode": "interactive", "autoApprove": "autoApprove"}}, timeout=120)
    chat = str(link.subscribe(resource, timeout=120).get("defaultChat") or "")
    link.subscribe(chat, timeout=60)
    message = {"text": "Reply with the single word: ok. Do not use any tool.", "origin": {"kind": "user"}}
    if model:
        message["model"] = ahp.model_choice(model, "")
    since = time.time()
    link.dispatch(chat, {"type": "chat/turnStarted", "turnId": str(uuid.uuid4()), "startedAt": ahp.utc_stamp(), "message": message})
    end = since + max(wait, 30) + 25
    while time.time() < end:
        link.next_notice(0.5)
    rows = []
    try:
        rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]
    except (OSError, ValueError):
        pass
    steps = {r["step"]: round(r["at"] / 1000.0 - since, 1) for r in rows}
    found = launches(folder, since)
    stopped = [f for f in found if "startup-timeout" in f[1]]
    verdict = ("STOPPED by Copilot %.2f s after the launch" % stopped[0][2]) if stopped else ("JOINED" if "joined" in steps else "neither (see the rows)")
    print("wait %5.1f s | %s | extension: started %s, joining %s, joined %s, sessionStart hook %s | Copilot's log: %s" % (
        wait, verdict, steps.get("started", "-"), steps.get("joining", "-"), steps.get("joined", "-"), steps.get("sessionStart hook", "-"),
        found or "no launch found"), flush=True)
    try:
        link.unsubscribe(chat, 20)
        link.unsubscribe(resource, 20)
    except Exception:  # noqa: BLE001
        pass


def main():
    print("ext-limit check | python %s | %s | waits %s | probe folders in %s" % (sys.version.split()[0], time.strftime("%Y-%m-%d %H:%M"), SECONDS, short(BASE)))
    BASE.mkdir(parents=True, exist_ok=True)
    link, host = connect()
    before = None
    try:
        before, root_state = canvases(link)
        print("canvasesEnabled before", before, "-> now", set_canvases(link, True))
        model = None
        if hasattr(ahp, "models_of"):
            for _ in range(10):
                model = next((m for m in ahp.models_of(root_state) if m.get("id") == getattr(ahp, "FUSION_ID", "")), None)
                if model or not ahp.models_of(root_state) == []:
                    break
                time.sleep(2)
                root_state = canvases(link)[1]
        print("model:", (model or {}).get("id", "the host's default"))
        for wait in SECONDS:
            one(link, wait, model)
    finally:
        try:
            if before is not None:
                print("canvasesEnabled put back to", set_canvases(link, bool(before)))
        finally:
            link.close()
            if host:
                host.stop()


if __name__ == "__main__":
    main()
