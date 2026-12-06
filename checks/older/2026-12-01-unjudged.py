"""Work-PC check: harness doctor says "In 1 of the newest 3 Copilot sessions in this folder ... no hook call on record".

Which session is it, when did it run, did the harness extension start in it, and what did the agent run there without a check?

Run in the harness folder (the one with `.harness`). Standard library only, Python 3.9+. It reads Copilot's records and the harness's
own records; it changes nothing and sends nothing.

  python 2026-12-01-unjudged.py            the newest 8 Copilot sessions of this folder, one line each
  python 2026-12-01-unjudged.py <id>       every tool call of one session (the first 8 characters of its id are enough)
  python 2026-12-01-unjudged.py events <id>  every event of one session in order (hooks and tool calls with their results, no prompt text),
                                             and the harness files that name it
"""
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path.cwd()
LOGS = ROOT / ".harness" / "runtime" / "logs"
EXT = ROOT / ".github" / "extensions" / "harness"
COPILOT = Path(os.environ.get("COPILOT_HOME") or (Path.home() / ".copilot"))
DOCTOR_READS = 5  # doctor looks at this many newest sessions of the folder
SHOW = 8
DAYS = 14


def stamp(text):
    """An ISO time of Copilot's records, as an aware datetime; None when it is not one."""
    if not isinstance(text, str):
        return None
    text = text.replace("Z", "+00:00")
    text = re.sub(r"\.(\d+)", lambda m: "." + (m.group(1) + "000000")[:6], text, count=1)
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def local(moment):
    return moment.astimezone().strftime("%m-%d %H:%M:%S") if moment else "-"


def same_folder(path):
    try:
        return os.path.normcase(os.path.realpath(path)) == os.path.normcase(os.path.realpath(str(ROOT)))
    except (OSError, ValueError):
        return False


def safe(value):
    return re.sub(r"[^A-Za-z0-9_.-]", "_", value).replace("..", "_").lstrip(".")[:120] or "unknown"


def rows(path):
    found = []
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            for line in handle:
                try:
                    found.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    return found


def harness_logs():
    """{file stem: number of hook rows} of the harness's own records."""
    found = {}
    for path in LOGS.glob("*/*.jsonl") if LOGS.is_dir() else []:
        try:
            with path.open(encoding="utf-8", errors="replace") as handle:
                found[path.stem] = found.get(path.stem, 0) + sum(1 for _ in handle)
        except OSError:
            continue
    return found


def launches():
    """{copilot session id: [end mark of each extension process Copilot started for it]} from Copilot's process logs."""
    found, folder = {}, COPILOT / "logs"
    for path in folder.glob("process-*.log") if folder.is_dir() else []:
        try:
            with path.open(encoding="utf-8", errors="replace") as handle:
                head = handle.read(3000)
            size = path.stat().st_size
            with path.open("rb") as handle:
                handle.seek(max(0, size - 4000))
                tail = handle.read().decode("utf-8", errors="replace")
        except OSError:
            continue
        if not head.startswith("=== launch") or "harness" not in head:
            continue
        sid = re.search(r"SESSION_ID=([0-9a-f-]{36})", head)
        marks = re.findall(r"^=== (startup-timeout|exit [^=]*?) ===", tail, re.M)
        found.setdefault(sid.group(1) if sid else "?", []).append(marks[-1] if marks else "running")
    return found


def floor():
    """Doctor's window: the last 14 days, and not before the extension files were last written."""
    start = datetime.now(timezone.utc) - timedelta(days=DAYS)
    for name in ("extension.mjs", "hooks.mjs"):
        path = EXT / name
        if path.is_file():
            start = max(start, datetime.fromtimestamp(path.stat().st_mtime, timezone.utc))
    return start


def sessions(since):
    """The Copilot sessions of this folder started since `since`, newest first: (id, start, events file)."""
    state = COPILOT / "session-state"
    found = []
    for path in state.glob("*/events.jsonl") if state.is_dir() else []:
        try:
            if path.stat().st_mtime < since.timestamp() - 86400:
                continue
            with path.open(encoding="utf-8", errors="replace") as handle:
                for _, line in zip(range(50), handle):
                    if '"session.start"' in line:
                        data = (json.loads(line).get("data") or {})
                        start = stamp(data.get("startTime"))
                        cwd = str((data.get("context") or {}).get("cwd") or "")
                        if start and start >= since and cwd and same_folder(cwd):
                            found.append((path.parent.name, start, path))
                        break
        except (OSError, ValueError):
            continue
    found.sort(key=lambda item: item[1], reverse=True)
    return found


def summary(events):
    out = {"tools": 0, "hooks": 0, "asked": [], "last": None, "resumes": 0}
    for row in events:
        kind, data = row.get("type"), row.get("data") or {}
        out["last"] = stamp(row.get("timestamp")) or out["last"]
        if kind == "tool.execution_start":
            out["tools"] += 1
        elif kind == "hook.start":
            out["hooks"] += 1
        elif kind == "session.resume":
            out["resumes"] += 1
        elif kind == "permission.requested" and (data.get("permissionRequest") or {}).get("kind") == "extension-permission-access":
            out["asked"].append(data.get("requestId"))
    answers = {}
    for row in events:
        data = row.get("data") or {}
        if row.get("type") == "permission.completed" and data.get("requestId") in out["asked"]:
            answers[data.get("requestId")] = ((data.get("result") or {}).get("kind") or "?")
    out["answers"] = [answers.get(item, "no answer") for item in out["asked"]]
    return out


def table():
    if not (ROOT / ".harness").is_dir():
        print("Run this in the harness folder (the one with .harness).")
        return
    since = floor()
    print("folder:", ROOT)
    print("window: sessions started since", local(since), "(the later of 14 days ago and the last write of the extension files)")
    print("Copilot records:", COPILOT)
    logged, started = harness_logs(), launches()
    found = sessions(since)
    if not found:
        print("no Copilot session of this folder in the window")
        return
    print()
    print("columns: start | last event | tool calls | hooks Copilot ran | harness hook rows | extension processes (end) | load question (answer) | verdict")
    print("* = one of the %d sessions doctor reads" % DOCTOR_READS)
    for index, (sid, start, path) in enumerate(found[:SHOW]):
        info = summary(rows(path))
        mine = logged.get(safe(sid), 0)
        ext = started.get(sid, [])
        verdict = "no tool calls" if not info["tools"] else ("judged" if mine else "NOT JUDGED")
        print("%s %s  %s  %s  tools %3d  hooks %3d  harness %4d  ext %s  asked %s  %s" % (
            "*" if index < DOCTOR_READS else " ", sid[:8], local(start), local(info["last"]), info["tools"], info["hooks"], mine,
            (str(len(ext)) + " (" + ", ".join(ext) + ")") if ext else "0",
            (str(len(info["asked"])) + " (" + ", ".join(info["answers"]) + ")") if info["asked"] else "0", verdict))
    bad = [sid[:8] for sid, _, path in found[:DOCTOR_READS] if summary(rows(path))["tools"] and not logged.get(safe(sid), 0)]
    print()
    if bad:
        print("NOT JUDGED:", ", ".join(bad), "-> run:  python 2026-12-01-unjudged.py", bad[0])
    else:
        print("every session doctor reads has harness records")


def detail(prefix):
    found = [item for item in sessions(datetime.now(timezone.utc) - timedelta(days=DAYS)) if item[0].startswith(prefix)]
    if not found:
        print("no session of this folder whose id starts with", prefix)
        return
    sid, start, path = found[0]
    events = rows(path)
    info = summary(events)
    print("session %s, started %s, last event %s, resumed %d times" % (sid, local(start), local(info["last"]), info["resumes"]))
    print("hooks Copilot ran: %d | harness hook rows: %d | load question: %s | extension processes: %s" % (
        info["hooks"], harness_logs().get(safe(sid), 0), ", ".join(info["answers"]) or "never asked", ", ".join(launches().get(sid, [])) or "none"))
    print()
    counts = {}
    for row in events:
        if row.get("type") == "tool.execution_start":
            name = str((row.get("data") or {}).get("toolName") or "?")
            counts[name] = counts.get(name, 0) + 1
    print("tool calls by name:", ", ".join("%s %d" % item for item in sorted(counts.items(), key=lambda kv: -kv[1])))
    print()
    print("each call (time, tool, command or file; first 100 characters):")
    shown = 0
    for row in events:
        if row.get("type") != "tool.execution_start":
            continue
        data = row.get("data") or {}
        args = data.get("arguments") if isinstance(data.get("arguments"), dict) else {}
        what = args.get("command") or args.get("path") or args.get("filePath") or args.get("file_path") or ""
        print("  %s  %-22s %s" % (local(stamp(row.get("timestamp"))), str(data.get("toolName") or "?")[:22], " ".join(str(what).split())[:100]))
        shown += 1
        if shown >= 60:
            print("  ... (first 60 shown)")
            break


def short(value, size=110):
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return " ".join(text.split())[:size]


def events(prefix):
    """Every event of one session in order (no prompt or answer text): sessions, hooks with their result, tool calls with theirs, permissions. Then where the harness's own files name the session."""
    found = [item for item in sessions(datetime.now(timezone.utc) - timedelta(days=DAYS)) if item[0].startswith(prefix)]
    if not found:
        print("no session of this folder whose id starts with", prefix)
        return
    sid, start, path = found[0]
    print("session", sid)
    print()
    names = {}
    for row in rows(path):
        kind, data, at = str(row.get("type") or "?"), row.get("data") or {}, local(stamp(row.get("timestamp")))
        if kind.startswith("session."):
            print("  %s  %s" % (at, kind))
        elif kind == "hook.start":
            names[data.get("hookInvocationId")] = data.get("hookType")
            print("  %s  hook.start  %s" % (at, data.get("hookType")))
        elif kind == "hook.end":
            output = data.get("output") if isinstance(data.get("output"), dict) else {}
            said = output.get("permissionDecision") or ("context" if output.get("additionalContext") else "") or ("-" if not output else short(sorted(output)))
            error = data.get("error")
            print("  %s  hook.end    %s  success=%s  %s%s" % (at, data.get("hookType") or names.get(data.get("hookInvocationId")), data.get("success"), said,
                                                      ("  error: " + short(error)) if error else ""))
        elif kind == "tool.execution_start":
            print("  %s  tool.start  %s" % (at, data.get("toolName")))
        elif kind == "tool.execution_complete":
            result = data.get("result") if isinstance(data.get("result"), dict) else {}
            error = data.get("error") or (result.get("content") if data.get("success") is False else "")
            print("  %s  tool.end    success=%s%s" % (at, data.get("success"), ("  " + short(error)) if error else ""))
        elif kind.startswith("permission."):
            request = data.get("permissionRequest") or {}
            result = data.get("result") or {}
            print("  %s  %s  %s" % (at, kind, request.get("kind") or result.get("kind") or ""))
        elif kind in ("user.message", "assistant.turn_start", "assistant.turn_end", "abort"):
            print("  %s  %s" % (at, kind))
    print()
    print("files under .harness/runtime that name this session:")
    hits = 0
    base = ROOT / ".harness" / "runtime"
    for item in base.rglob("*") if base.is_dir() else []:
        try:
            if item.is_file() and item.stat().st_size < 50 * 1024 * 1024 and sid[:8] in item.read_text(encoding="utf-8", errors="replace"):
                print("  ", item.relative_to(ROOT), "(%s)" % local(datetime.fromtimestamp(item.stat().st_mtime, timezone.utc)))
                hits += 1
        except OSError:
            continue
    if not hits:
        print("   none")


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "events":
        events(sys.argv[2])
    elif len(sys.argv) > 1:
        detail(sys.argv[1])
    else:
        table()
