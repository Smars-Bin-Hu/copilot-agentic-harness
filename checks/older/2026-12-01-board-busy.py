"""Work-PC check: is the board's background thread kept busy by opening and closing old chats, and why does the agent host restart chat sessions?

Read only: it reads the agent host's log and the task records of this harness folder, and prints counts and times. No task name, no message text.
It changes nothing and sends nothing. No Copilot call, no credits. Standard library only, Python 3.9+.

  python 2026-12-01-board-busy.py [--hours N]

Run it in the harness folder (the one with `.harness`). --hours: how far back the host log is read (default 4).

Part 1: open tasks: how many have a Copilot session and a chat the board found, and how many have a session but no chat (the board keeps looking for those).
Part 2: the host log in 10-minute steps: chats the board opened and let go again ("Evicting idle session ... triggered by unsubscribe"),
        sessions the host prepared (create, resume), and session restarts.
Part 3: every session restart ("Session configuration changed, refreshing session") with its time and reason.
"""
import json
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path.cwd()
STAMP = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\.\d{3} \[\w+\] (.*)$")


def hours():
    rest = sys.argv[1:]
    if rest[:1] == ["--hours"] and len(rest) > 1:
        return float(rest[1])
    if rest:
        sys.exit(__doc__)
    return 4.0


def part1():
    print("== Part 1: open tasks and their chats ==")
    base = ROOT / ".workspace" / "sandbox" / "tasks"
    counts = {"session and chat": 0, "session, no chat": 0, "no session yet": 0}
    for path in sorted(base.glob("*/.task/task.json")) if base.is_dir() else []:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if data.get("status") != "open":
            continue
        has_chat = bool((data.get("chat") or {}).get("session"))
        if not data.get("session_id"):
            counts["no session yet"] += 1
        elif has_chat:
            counts["session and chat"] += 1
        else:
            counts["session, no chat"] += 1
    total = sum(counts.values())
    print("open tasks: %d" % total)
    for key, value in counts.items():
        print("  %-18s %d" % (key, value))
    if counts["session, no chat"]:
        print("  -> the board reads old chats again and again to find these")


def logs(since):
    base = ROOT / ".harness" / "runtime" / "agent-host"
    found = sorted(base.rglob("agenthost.log"), key=lambda p: p.stat().st_mtime) if base.is_dir() else []
    return [p for p in found if datetime.fromtimestamp(p.stat().st_mtime) >= since]


def main():
    span = hours()
    since = datetime.now() - timedelta(hours=span)
    print("board-busy | python %s | %s | last %g h" % (sys.version.split()[0], datetime.now().strftime("%Y-%m-%d %H:%M"), span))
    part1()
    buckets, restarts = {}, []
    files = logs(since)
    for path in files:
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            match = STAMP.match(line)
            if not match:
                continue
            at = datetime.strptime(match.group(1), "%Y-%m-%d %H:%M:%S")
            if at < since:
                continue
            body = match.group(2)
            key = at.replace(minute=at.minute - at.minute % 10, second=0)
            row = buckets.setdefault(key, [0, 0, 0, 0])
            if "Evicting idle session" in body and "unsubscribe" in body:
                row[0] += 1
            elif "Preparing SDK session: kind=create" in body:
                row[1] += 1
            elif "Preparing SDK session: kind=resume" in body:
                row[2] += 1
            elif "refreshing session" in body:
                row[3] += 1
                reason = re.search(r"reason=([^,]+)", body)
                operation = re.search(r"operation=([^,]+)", body)
                restarts.append((at, reason.group(1) if reason else "(no reason in the line)", operation.group(1) if operation else "?"))
    print("\n== Part 2: the agent host's log in 10-minute steps (%d log file(s)) ==" % len(files))
    if not buckets:
        print("no host line in the window")
    else:
        print("  %-16s %10s %8s %8s %9s" % ("from", "let go", "create", "resume", "restart"))
        for key in sorted(buckets):
            gone, made, back, again = buckets[key]
            print("  %-16s %10d %8d %8d %9d" % (key.strftime("%m-%d %H:%M"), gone, made, back, again))
        print("  let go = a chat the board opened and closed again (the host then drops it from memory)")
    print("\n== Part 3: session restarts and why ==")
    if not restarts:
        print("none in the window")
    for at, reason, operation in restarts[-30:]:
        print("  %s  %-28s on %s" % (at.strftime("%m-%d %H:%M:%S"), reason, operation))


if __name__ == "__main__":
    main()
