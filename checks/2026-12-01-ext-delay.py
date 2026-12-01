"""Work-PC check: where do the 24-41 s go between the board's send and Copilot's question "load the extension?"

Read only: it reads the agent host's logs, Copilot's own records in %USERPROFILE%\\.copilot and the board's presence.json,
prints, and starts node and PowerShell a few times to time them (they run `-e 0` or import a file, nothing else).
It changes nothing and sends nothing. No Copilot call, no credits. Standard library only, Python 3.9+.

  python 2026-12-01-ext-delay.py [harness folder ...] [--hours N]

Folders default to the current one (the folder with `.harness`). --hours: how far back the records are read (default 48).

Part 1: the agent host's own timing of each turn (AgentHostFirstProgress): how long until the first progress, split into stages.
        Then, for the slow turns, the host lines of that Copilot session (message text left out).
Part 2: Copilot's records of each "load the extension?" question: when the session started or resumed, when Copilot launched
        the extension process (the launch time is in the name of its log file), when it asked, when the answer came,
        and when the first hook ran.
Part 3: the process chain of a running harness extension (from presence.json): is PowerShell between the host and node?
Part 4: how long the host's node takes to start, to import the Copilot SDK, and to start through PowerShell's call operator.
"""
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

HOME = Path.home()
COPILOT = Path(os.environ.get("COPILOT_HOME") or HOME / ".copilot")
WINDOWS = os.name == "nt"
STAMP = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}) \[(\w+)\] (.*)$")
PREP = re.compile(r"\[Copilot:([0-9a-f-]{36})\] Preparing SDK session: kind=(\w+), configuration=[\w-]+:/([0-9a-f-]{36})")
QUOTED = re.compile(r'"[^"]*"')
KEEP = ("Preparing SDK session", "sendMessage called", "refreshing session", "Managed settings resolved", "Abort",
        "Session error", "session.send() returned", "SDK session attached", "disconnect", "xtension", "ermission")


def tidy(text):
    return str(text).replace(str(HOME), "~")


def args():
    roots, hours, rest = [], 48.0, sys.argv[1:]
    while rest:
        item = rest.pop(0)
        if item == "--hours" and rest:
            hours = float(rest.pop(0))
        else:
            roots.append(Path(item))
    return roots or [Path.cwd()], hours


def host_logs(roots):
    found = []
    for root in roots:
        base = root / ".harness" / "runtime" / "agent-host"
        if base.is_dir():
            found.extend(base.rglob("agenthost.log"))
    return sorted(found, key=lambda p: p.stat().st_mtime)


def local(text):
    """'2026-11-30 15:12:31.632' (host log, local time) -> aware datetime."""
    return datetime.strptime(text, "%Y-%m-%d %H:%M:%S.%f").astimezone()


def part1(roots, since):
    print("== Part 1: the host's timing of each turn ==")
    logs = [p for p in host_logs(roots) if datetime.fromtimestamp(p.stat().st_mtime).astimezone() >= since]
    if not logs:
        print("no agent host log under", ", ".join(tidy(r / ".harness/runtime/agent-host") for r in roots))
        return []
    turns, slow = [], []
    for path in logs:
        chat_of_turn, sdk_of_chat, lines, mine = {}, {}, [], []
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            match = STAMP.match(line)
            if not match:
                continue
            when, body = match.group(1), match.group(3)
            lines.append((when, body))
            prep = PREP.search(body)
            if prep:
                sdk_of_chat[prep.group(3)] = prep.group(1)
            if "[AgentHostTurnTiming]" in body or "[AgentHostFirstProgress]" in body:
                try:
                    data = json.loads(body.split("] ", 1)[1])
                except (IndexError, ValueError):
                    continue
                if "[AgentHostTurnTiming]" in body:
                    chat_of_turn[data.get("turnId")] = str(data.get("sessionId") or "").rsplit("/", 1)[-1]
                else:
                    mine.append((when, path, data, chat_of_turn, sdk_of_chat))
        turns.extend(mine)
        for _, _, data, chats, sdks in mine:
            sdk = sdks.get(chats.get(data.get("turnId"), ""), "")
            if (data.get("timeToFirstProgress") or 0) >= 10000 and sdk:
                slow.append((sdk, path, lines))
    print("host logs read: %d (newest %s)" % (len(logs), tidy(logs[-1].parent.name)))
    for when, path, data, chats, sdks in turns[-15:]:
        sdk = sdks.get(chats.get(data.get("turnId"), ""), "")
        stages = dict(data.get("sendStages") or {}, **(data.get("providerStages") or {}))
        big = ", ".join("%s %.1f s" % (k, v / 1000.0) for k, v in sorted(stages.items(), key=lambda kv: -kv[1]) if v >= 1000)
        print("%s  sdk %s  first progress %5.1f s  dispatch %4.1f s  | over 1 s: %s" % (
            when[5:19], sdk[:8] or "?", (data.get("timeToFirstProgress") or 0) / 1000.0,
            (data.get("timeToProviderDispatch") or 0) / 1000.0, big or "none"))
        print("      all stages ms:", json.dumps(stages, separators=(",", ":")))
    seen = set()
    for sdk, path, lines in slow[-4:]:
        if sdk in seen:
            continue
        seen.add(sdk)
        print("-- host lines of the slow session %s (%s)" % (sdk[:8], path.parent.name))
        for when, body in [(w, b) for w, b in lines if sdk in b and any(k in b for k in KEEP)][-25:]:
            print("  ", when[11:], QUOTED.sub('"…"', body.replace("[Copilot:%s] " % sdk, ""))[:170])
    return turns


def events_of(path):
    rows = []
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            for line in handle:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    return rows


def when(row):
    try:
        return datetime.strptime(row["timestamp"].replace("Z", "+0000"), "%Y-%m-%dT%H:%M:%S.%f%z")
    except (KeyError, ValueError, TypeError):
        return None


def launches(since):
    """{copilot session id: [(launch time, pid, module file name)]} from %USERPROFILE%/.copilot/logs/process-<ms>-<pid>.log."""
    found, folder = {}, COPILOT / "logs"
    for path in folder.glob("process-*.log") if folder.is_dir() else []:
        parts = path.stem.split("-")
        try:
            at = datetime.fromtimestamp(int(parts[1]) / 1000.0, timezone.utc)
        except (IndexError, ValueError):
            continue
        if at < since:
            continue
        try:
            with path.open(encoding="utf-8", errors="replace") as handle:
                head = handle.read(3000)
            size = path.stat().st_size
            with path.open("rb") as handle:
                handle.seek(max(0, size - 4000))
                tail = handle.read().decode("utf-8", errors="replace")
            ended = path.stat().st_mtime - at.timestamp()
        except OSError:
            continue
        if not head.startswith("=== launch"):
            continue
        sid = re.search(r"SESSION_ID=([0-9a-f-]{36})", head)
        module = re.search(r"module=(\S+)", head)
        sdk = re.search(r"COPILOT_SDK_PATH=([^,\n]+)", head)
        marks = re.findall(r"^=== (startup-timeout|exit [^=]*?) ===", tail, re.M)
        end = ("%s after %.1f s" % (" / ".join(marks), ended)) if marks else "still running or no end line (%.0f s)" % ended
        found.setdefault(sid.group(1) if sid else "?", []).append(
            (at, parts[2] if len(parts) > 2 else "?", Path(module.group(1)).parent.name if module else "?", sdk.group(1).strip() if sdk else "", end))
    return found


def part2(since):
    print("\n== Part 2: Copilot's records of each load question ==")
    state = COPILOT / "session-state"
    if not state.is_dir():
        print("no", tidy(state))
        return []
    started = launches(since)
    files = [p for p in state.glob("*/events.jsonl") if datetime.fromtimestamp(p.stat().st_mtime, timezone.utc) >= since]
    files.sort(key=lambda p: p.stat().st_mtime)
    rows_out = 0
    print("columns: seconds after the session started or resumed. launch = Copilot started the extension's process;"
          " asked = the load question; answer; hook = first hook (sessionStart). '-' = none.")
    print("ext: the process's end line. startup-timeout = Copilot stopped it because it had not joined within its limit (30 s on the Mac).")
    for path in files[-25:]:
        sid = path.parent.name
        rows = events_of(path)
        anchor = None
        for index, row in enumerate(rows):
            kind = row.get("type")
            if kind in ("session.start", "session.resume"):
                anchor = (when(row), kind.split(".")[1])
                continue
            data = row.get("data") or {}
            request = data.get("permissionRequest") or {}
            if kind != "permission.requested" or request.get("kind") != "extension-permission-access" or not anchor or not anchor[0]:
                continue
            asked = when(row)
            answer, hook = None, None
            for later in rows[index + 1:]:
                ldata = later.get("data") or {}
                if later.get("type") == "permission.completed" and ldata.get("requestId") == data.get("requestId") and answer is None:
                    answer = (when(later), ((ldata.get("result") or {}).get("kind") or "?"))
                if later.get("type") == "hook.start" and hook is None:
                    hook = when(later)
                if later.get("type") in ("session.start", "session.resume", "session.shutdown"):
                    if answer is None:
                        answer = (when(later), later.get("type").split(".")[1] + " first")
                    break
            near = [l for l in started.get(sid, []) if anchor[0] - timedelta(seconds=5) <= l[0] <= asked + timedelta(seconds=1)]
            for extra in near[:-1]:  # an earlier process of the same question: did Copilot give up on it?
                print("%s  %s          launch %6.1f  (an earlier extension process, pid %s: %s)" % (
                    sid[:8], " " * 14, (extra[0] - anchor[0]).total_seconds(), extra[1], extra[4]))
            rel = lambda t: "%6.1f" % (t - anchor[0]).total_seconds() if t else "     -"
            print("%s  %s %-6s  launch %s  asked %s  answer %s (%s)  hook %s  ext %s" % (
                sid[:8], anchor[0].astimezone().strftime("%m-%d %H:%M:%S"), anchor[1], rel(near[-1][0]) if near else "     -",
                rel(asked), rel(answer[0]) if answer else "     -", answer[1] if answer else "none", rel(hook),
                ("%s pid %s, %s" % (near[-1][2], near[-1][1], near[-1][4])) if near else "-"))
            rows_out += 1
    if not rows_out:
        print("no load question in Copilot's records since", since.astimezone().strftime("%m-%d %H:%M"))
    for sid, items in sorted(started.items(), key=lambda kv: kv[1][0][0]):
        for at, pid, folder, _, end in items:
            if "startup-timeout" in end:
                print("%s  %s  extension pid %s (%s) never joined, so no question: %s" % (sid[:8], at.astimezone().strftime("%m-%d %H:%M:%S"), pid, folder, end))
    return started


def chain(pid):
    script = ("$p=%d; for($i=0;$i -lt 4 -and $p;$i++){ $x=Get-CimInstance Win32_Process -Filter \"ProcessId=$p\";"
              " if(-not $x){break}; '{0}|{1}|{2}|{3}|{4}' -f $x.Name,$x.ProcessId,$x.ParentProcessId,$x.CreationDate.ToString('HH:mm:ss.fff'),$x.CommandLine;"
              " $p=$x.ParentProcessId }") % pid
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True, text=True, timeout=60)
        return out.stdout.strip().splitlines() or [out.stderr.strip()[:200]]
    except (OSError, subprocess.SubprocessError) as error:
        return ["could not ask Windows: %s" % error]


def part3(roots):
    print("\n== Part 3: the process chain of a running harness extension ==")
    shown = 0
    for root in roots:
        path = root / ".harness" / "runtime" / "presence.json"
        if not path.is_file():
            continue
        try:
            sessions = json.loads(path.read_text(encoding="utf-8")).get("sessions") or {}
        except (OSError, ValueError):
            continue
        live = sorted(((v.get("since") or 0, k, v) for k, v in sessions.items() if v.get("state") == "connected" and v.get("pid")), reverse=True)
        for since, sid, item in live[:1]:
            print("%s: session %s pid %s (newest connected)" % (tidy(root), sid[:8], item.get("pid")))
            if not WINDOWS:
                print("   (not Windows: skipped)")
                continue
            for line in chain(int(item["pid"])):
                name, pid, parent, created, command = (line.split("|", 4) + ["", "", "", "", ""])[:5]
                print("   %-16s pid %-6s parent %-6s made %s  %s" % (name, pid, parent, created, tidy(command)[:150]))
            shown += 1
    if not shown:
        print("no connected extension in presence.json: open a task on the board, send one message, then run again (optional)")


def timed(command, env=None):
    start = time.perf_counter()
    try:
        out = subprocess.run(command, capture_output=True, text=True, timeout=180, env=env)
    except (OSError, subprocess.SubprocessError) as error:
        return None, str(error)[:120]
    return time.perf_counter() - start, (out.stdout.strip() or out.stderr.strip())[:120]


def part4(started):
    print("\n== Part 4: how long node takes to start ==")
    sdks = sorted(((l[0], l[3]) for items in started.values() for l in items if l[3]), reverse=True)
    timeouts = [l for items in started.values() for l in items if "startup-timeout" in l[4]]
    print("extension processes Copilot stopped with startup-timeout in the window: %d" % len(timeouts))
    sdk = Path(sdks[0][1]) if sdks else None
    if not sdk or not sdk.is_dir():
        servers = sorted((HOME / ".vscode" / "cli" / "servers").glob("Stable-*/server"), key=lambda p: p.stat().st_mtime)
        hits = sorted(servers[-1].glob("node_modules/@*/copilot-sdk-*/copilot-sdk")) if servers else []
        sdk = hits[0] if hits else None
    if not sdk:
        print("Copilot SDK not found")
        return
    server = sdk.parents[3]
    node = server / ("node.exe" if WINDOWS else "node")
    print("node:", tidy(node), "| SDK:", tidy(sdk))
    if not node.is_file():
        print("node not found")
        return
    entry = (sdk / "extension.js").as_uri()
    code = "const t=Date.now(); await import(%s); console.log('import ' + (Date.now()-t) + ' ms')" % json.dumps(entry)
    runs = [("node -e 0", [str(node), "-e", "0"]),
            ("node, import the SDK", [str(node), "--input-type=module", "-e", code])]
    if WINDOWS:
        runs.append(("PowerShell & node -e 0", ["powershell", "-NoProfile", "-NonInteractive", "-Command", "& '%s' -e 0" % node]))
        runs.append(("PowerShell alone", ["powershell", "-NoProfile", "-NonInteractive", "-Command", "exit 0"]))
    env = dict(os.environ)
    env.pop("NODE_OPTIONS", None)
    for label, command in runs:
        results = [timed(command, env) for _ in range(3)]
        print("%-24s %s   %s" % (label, "  ".join("%5.2f s" % r[0] if r[0] is not None else "  err" for r in results), tidy(results[-1][1])))


def main():
    roots, hours = args()
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    print("ext-delay check | python %s | %s | folders: %s" % (sys.version.split()[0], datetime.now().strftime("%Y-%m-%d %H:%M"), ", ".join(tidy(r) for r in roots)))
    part1(roots, since)
    started = part2(since)
    part3(roots)
    part4(started)


if __name__ == "__main__":
    main()
