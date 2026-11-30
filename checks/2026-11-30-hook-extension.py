"""Work-PC check of the hook extension (stage 2): every tool call judged by the Copilot extension, no Python hook process per call.

Run in the harness folder (the one with `.harness`). Standard library only, Python 3.9+. It reads the harness's own records and the process list; it changes nothing and sends nothing.

  python 2026-11-30-hook-extension.py ext            the extension processes the board knows (presence.json) and their state
  python 2026-11-30-hook-extension.py watch [min]    every 5 s for [min] minutes (default 15): Python processes that run the hook (launch.py / hook.py), and harness extension processes
  python 2026-11-30-hook-extension.py report [hours] the hook records of the last [hours] (default 1): by event and path, and how long Copilot waited for PreToolUse
"""
import json
import os
import platform
import statistics
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path.cwd()
LOGS = ROOT / ".harness" / "runtime" / "logs"
PRESENCE = ROOT / ".harness" / "runtime" / "presence.json"


def commands():
    """The command line of every process (empty strings for those that cannot be read)."""
    if platform.system() == "Windows":
        ps = ["powershell", "-NoProfile", "-Command", "Get-CimInstance Win32_Process | ForEach-Object { $_.CommandLine }"]
        out = subprocess.run(ps, capture_output=True, text=True, errors="replace").stdout
    else:
        out = subprocess.run(["ps", "-axo", "command"], capture_output=True, text=True, errors="replace").stdout
    return [line.strip() for line in out.splitlines()]


def counts():
    lines = commands()
    norm = [line.replace("\\", "/") for line in lines]
    hook = sum(1 for line in norm if "python" in line.lower() and (".harness/engine/launch.py" in line or ".harness/engine/hook.py" in line))
    ext = sum(1 for line in norm if "node" in line.lower() and "extension" in line.lower())
    return hook, ext


def ext():
    if not PRESENCE.is_file():
        print("no presence.json: the board is not running, or no harness extension has connected yet")
        return
    data = json.loads(PRESENCE.read_text(encoding="utf-8"))
    sessions = data.get("sessions") or {}
    print("board service pid %s | %d chat(s) seen" % (data.get("pid"), len(sessions)))
    for session, rec in sorted(sessions.items(), key=lambda item: -(item[1].get("since") or 0)):
        when = datetime.fromtimestamp(rec.get("since") or 0).strftime("%H:%M:%S")
        print("  %s...  %-9s since %s  extension pid %s  %s" % (session[:8], rec.get("state"), when, rec.get("pid", "-"), rec.get("why", "")))
    print("To stop one extension (step 4): taskkill /PID <extension pid> /F")


def watch(minutes):
    end = time.time() + minutes * 60
    most = 0
    print("time      python-hook  extension")
    while time.time() < end:
        hook, extn = counts()
        most = max(most, hook)
        print("%s  %11d  %9d" % (time.strftime("%H:%M:%S"), hook, extn), flush=True)
        time.sleep(5)
    print("most Python hook processes seen at once: %d" % most)


def records(hours):
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    for path in sorted(LOGS.rglob("*.jsonl")):
        if path.name.startswith("hook-errors"):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            try:
                row = json.loads(line)
                at = datetime.fromisoformat(str(row.get("at")))
            except (ValueError, TypeError):
                continue
            if isinstance(row, dict) and row.get("event") and at >= since:
                yield row


def pct(values, p):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(p / 100 * (len(ordered) - 1))))]


def report(hours):
    rows = list(records(hours))
    if not rows:
        print("no hook records in the last %g hour(s)" % hours)
        return
    table = {}
    for row in rows:
        key = (row.get("event"), row.get("via") or "-")
        table[key] = table.get(key, 0) + 1
    print("hook records, last %g hour(s): %d" % (hours, len(rows)))
    print("  %-22s %-9s %s" % ("event", "path", "count"))
    for (event, via), n in sorted(table.items()):
        print("  %-22s %-9s %d" % (event, via, n))
    local = sum(1 for row in rows if row.get("via") == "local")
    print("judged by a Python hook process (via local): %d   by the board's service: %d" % (local, sum(1 for row in rows if row.get("via") == "service")))
    pre = [float((row.get("t") or {}).get("since")) for row in rows if row.get("event") == "PreToolUse" and isinstance((row.get("t") or {}).get("since"), (int, float))]
    if pre:
        secs = [value / 1000 for value in pre]
        print("PreToolUse, Copilot's wait (s): n %d  median %.1f  p90 %.1f  max %.1f" % (len(secs), statistics.median(secs), pct(secs, 90), max(secs)))
    sessions = {row.get("session_id") for row in rows}
    print("sessions: %d   extension processes (distinct pid of service rows): %d" % (len(sessions), len({row.get("pid") for row in rows if row.get("via") == "service"})))
    print("denied PreToolUse: %d" % sum(1 for row in rows if row.get("event") == "PreToolUse" and row.get("decision") == "deny"))


def main():
    what = sys.argv[1] if len(sys.argv) > 1 else "report"
    arg = float(sys.argv[2]) if len(sys.argv) > 2 else None
    if what == "ext":
        ext()
    elif what == "watch":
        watch(arg or 15)
    elif what == "report":
        report(arg or 1)
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
