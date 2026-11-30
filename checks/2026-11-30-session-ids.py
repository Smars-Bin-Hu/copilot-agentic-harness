"""Work-PC check: does the board look up the harness extension under the right id?

Run in the harness folder (the one with `.harness`) while the board runs. Standard library only, Python 3.9+.
It reads the harness's own records and the agent host's log; it changes nothing and sends nothing. No Copilot call.

  python 2026-11-30-session-ids.py [hours] [host log]     hours of hook records to show (default 2); parts 5 and 6 read the newest agent host log,
                                                         or the one whose folder name holds [host log] (for example 20261130T150840)

Part 1: the extension reports the Copilot SDK session id (presence.json). The board looks it up by the tail of the chat address
(`ahp-session:/<id>`). The agent host log says which SDK id belongs to which chat address. If no extension id equals any chat
address, the board can never find the extension of its own chats.
Part 2: the last tool calls the hook judged: what the harness decided (`none` = it let the call pass) and who judged it (`via`).
Part 3: the newest hook record files: which session, which events, when the last one was written (does the extension of the open chats judge anything?).
Part 4: the last lines of the agent host log about extensions, hooks and confirmations.
Part 5: when the newest agent host made each chat's Copilot session (create or resume), and the board's lines about turning the extension on.
Part 6: every host log line of the sessions whose tool calls waited for Copilot's own confirmation; and the extension's load question in the tasks' chat streams.
"""
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path.cwd()
RUNTIME = ROOT / ".harness" / "runtime"
PRESENCE = RUNTIME / "presence.json"
HOST = RUNTIME / "agent-host"
HOOKLOGS = RUNTIME / "logs" / "vscode"
LINE = re.compile(r"\[Copilot:([0-9a-f-]{36})\] Preparing SDK session: kind=(\w+), configuration=([\w-]+):/([0-9a-f-]{36})")


def short(value):
    return str(value or "")[:8]


def links():
    """{sdk id: chat address id} from every agent host log under the board's host folder, and the files read."""
    found, files = {}, sorted(HOST.rglob("agenthost.log"), key=lambda p: p.stat().st_mtime) if HOST.is_dir() else []
    for path in files:
        try:
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                match = LINE.search(line)
                if match:
                    found[match.group(1)] = match.group(4)
        except OSError:
            continue
    return found, files


def part1():
    print("== Part 1: ids ==")
    if not PRESENCE.is_file():
        print("no presence.json: the board is not running, or no extension has connected yet")
        return
    sessions = (json.loads(PRESENCE.read_text(encoding="utf-8")).get("sessions") or {})
    found, files = links()
    print("agent host logs read: %d (%s)" % (len(files), files[-1] if files else "none found under " + str(HOST)))
    print("chats in the host log: %d" % len(found))
    addresses = set(found.values())
    same = 0
    print("extension id  state      in host log  its chat address  same id")
    for sid, rec in sorted(sessions.items(), key=lambda item: -(item[1].get("since") or 0)):
        address = found.get(sid)
        equal = sid in addresses
        same += 1 if equal else 0
        print("%-12s  %-9s  %-11s  %-16s  %s" % (short(sid), rec.get("state"), "yes" if address else "no", short(address) or "-", "yes" if equal else "NO"))
    if sessions and found and same == 0:
        print("RESULT: no extension id equals a chat address: the board cannot find the extension of its chats (the cause)")
    elif sessions and same == len(sessions):
        print("RESULT: every extension id equals a chat address: the cause is something else")
    else:
        print("RESULT: mixed or not enough data (%d of %d equal)" % (same, len(sessions)))


def part2(hours):
    print()
    print("== Part 2: tool calls of the last %g h ==" % hours)
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    rows = []
    for path in sorted(HOOKLOGS.glob("*.jsonl"), key=lambda p: p.stat().st_mtime)[-40:] if HOOKLOGS.is_dir() else []:
        try:
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    row = json.loads(line)
                    if row.get("event") != "PreToolUse":
                        continue
                    when = datetime.fromisoformat(str(row.get("at")).replace("Z", "+00:00"))
                except (ValueError, TypeError, AttributeError):
                    continue
                if when >= since:
                    rows.append((when, row))
        except OSError:
            continue
    rows.sort(key=lambda item: item[0])
    print("time      session   tool              kind     decision  via      why")
    for when, row in rows[-20:]:
        print("%s  %-8s  %-16s  %-7s  %-8s  %-7s  %s" % (when.astimezone().strftime("%H:%M:%S"), short(row.get("session_id")), str(row.get("tool_name"))[:16],
                                                    str(row.get("tool_kind") or "")[:7], row.get("decision"), row.get("via"), row.get("why") or ""))
    print("%d call(s) in all" % len(rows))


def part3(hours):
    print()
    print("== Part 3: newest hook record files (last %g h) ==" % hours)
    live = set()
    if PRESENCE.is_file():
        live = set((json.loads(PRESENCE.read_text(encoding="utf-8")).get("sessions") or {}).keys())
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    files = sorted(HOOKLOGS.glob("*.jsonl"), key=lambda p: p.stat().st_mtime)[-12:] if HOOKLOGS.is_dir() else []
    print("file      written   open chat  events (count)")
    for path in files:
        counts, last = {}, ""
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                row = json.loads(line)
                when = datetime.fromisoformat(str(row.get("at")).replace("Z", "+00:00"))
                if when.tzinfo is None or when < since:
                    continue
            except (ValueError, TypeError, AttributeError):
                continue
            name = str(row.get("event"))
            counts[name] = counts.get(name, 0) + 1
        print("%-8s  %s  %-9s  %s" % (path.stem[:8], datetime.fromtimestamp(path.stat().st_mtime).strftime("%H:%M:%S"), "yes" if path.stem in live else "no",
                                       ", ".join("%s %d" % item for item in sorted(counts.items())) or "-"))


def part4():
    print()
    print("== Part 4: agent host log, lines about extensions, hooks, confirmations (last 25) ==")
    files = sorted(HOST.rglob("agenthost.log"), key=lambda p: p.stat().st_mtime) if HOST.is_dir() else []
    if not files:
        print("no agenthost.log under " + str(HOST))
        return
    words = re.compile(r"extension|hook|confirm", re.I)
    found = [line for line in files[-1].read_text(encoding="utf-8", errors="replace").splitlines() if words.search(line)]
    for line in found[-25:]:
        print(line[:170])
    print("%d such line(s) in %s" % (len(found), files[-1].name))


def host_logs():
    """The agent host logs, oldest first; with a second argument, only the one whose folder name holds it."""
    files = sorted(HOST.rglob("agenthost.log"), key=lambda p: p.stat().st_mtime) if HOST.is_dir() else []
    if len(sys.argv) > 2:
        files = [path for path in files if sys.argv[2] in path.parent.name]
    return files


def part5():
    print()
    print("== Part 5: newest agent host: sessions made, in order; board lines about the extension ==")
    files = host_logs()
    if files:
        made = re.compile(r"^(\S+ \S+) .*\[Copilot:([0-9a-f-]{36})\] Preparing SDK session: kind=(\w+), configuration=[\w-]+:/([0-9a-f-]{36})")
        sent = re.compile(r"^(\S+ \S+) .*\[Copilot:([0-9a-f-]{36})\] sendMessage called")
        other = re.compile(r"canvas|xtension|configChanged|Evicting|disconnect|attached", re.I)
        lines = files[-1].read_text(encoding="utf-8", errors="replace").splitlines()
        print("host log %s, first line: %s" % (files[-1].parent.name, lines[0][:23] if lines else "-"))
        for line in lines:
            m = made.search(line)
            if m:
                print("%s  made %-6s  session %s  chat %s" % (m.group(1)[11:19], m.group(3), short(m.group(2)), short(m.group(4))))
                continue
            m = sent.search(line)
            if m:
                print("%s  send         session %s" % (m.group(1)[11:19], short(m.group(2))))
                continue
            if other.search(line):
                print("%s  %s" % (line[11:19], line[24:].strip()[:140]))
    board = RUNTIME / "board.log"
    if board.is_file():
        words = re.compile(r"guardon|turn on|extension|restart|host", re.I)
        found = [line for line in board.read_text(encoding="utf-8", errors="replace").splitlines() if words.search(line)]
        print("board.log (no times; in order), last 15 such lines:")
        for line in found[-15:]:
            print("  " + line[:150])


def part6(hours):
    print()
    print("== Part 6: sessions whose calls waited for Copilot's confirmation: all their host lines ==")
    files = host_logs()
    if files:
        lines = files[-1].read_text(encoding="utf-8", errors="replace").splitlines()
        asked = []
        for line in lines:
            m = re.search(r"\[Copilot:([0-9a-f-]{36})\] Requesting confirmation", line)
            if m and m.group(1) not in asked:
                asked.append(m.group(1))
        for sid in asked:
            mine = [line for line in lines if sid in line and "Requesting confirmation" not in line]
            print("-- session %s: %d line(s) besides the confirmations" % (short(sid), len(mine)))
            for line in mine[:30]:
                print("  " + line[11:23] + " " + line[24:].replace("[Copilot:" + sid + "]", "")[:150])
    print()
    print("-- the extension's load question in the tasks' chat streams (last %g h)" % hours)
    since = datetime.now().timestamp() - hours * 3600
    tasks = ROOT / ".workspace" / "sandbox" / "tasks"
    shown = 0
    for stream in sorted(tasks.glob("*/.task/stream.jsonl")) if tasks.is_dir() else []:
        if stream.stat().st_mtime < since:
            continue
        started = {}
        for line in stream.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("k") == "turn":
                started[row.get("turn")] = str(row.get("at") or "")
            if "extension_permission_consent" not in line and "wants to load" not in line:
                continue
            call = ((row.get("part") or {}).get("toolCall") or {}) if isinstance(row.get("part"), dict) else {}
            keep = {key: call.get(key) for key in ("status", "confirmed", "reason", "selectedOptionId", "invocationMessage", "pastTenseMessage", "options") if key in call}
            print("  %-22s turn at %s  t=%s" % (stream.parent.parent.name[:22], started.get(row.get("turn"), "?")[11:19], row.get("t")))
            print("     " + json.dumps(keep, ensure_ascii=False)[:600])
            shown += 1
    print("  %d such line(s)" % shown)


if __name__ == "__main__":
    hours = float(sys.argv[1]) if len(sys.argv) > 1 else 2.0
    if len(sys.argv) > 2:
        print("host log: only the one whose folder holds %r: %s" % (sys.argv[2], [str(path.parent.name) for path in host_logs()] or "none found"))
    part1()
    part2(hours)
    part3(hours)
    part4()
    part5()
    part6(hours)
