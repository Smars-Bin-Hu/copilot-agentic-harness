"""Work-PC check: one chat, one time window, in order. Who answered "load the extension?", and why the turn was stopped.

Read only: it reads Copilot's records in %USERPROFILE%\\.copilot, the agent host's log, and the board's records of this harness folder,
and prints. It changes nothing and sends nothing. No Copilot call, no credits. Standard library only, Python 3.9+.
Message text is never printed (only kinds, tool names, times).

  python 2026-12-01-consent-trace.py <copilot session id, first 8 letters> [--task NAME] [--day YYYY-MM-DD] [--from HH:MM] [--to HH:MM]

Run it in the harness folder (the one with `.harness`). --from/--to are local times of --day (default today); without them: the last 2 hours.

Part 1: Copilot's events of that session: turns, the load question and its answer, hooks, tool calls, aborts.
Part 2: the extension processes Copilot started for that session, and the end of each one's log.
Part 3: the agent host's log lines of that time about that session, extensions, permissions and aborts.
Part 4: the board's side: the task's record lines and sends (with --task), the judging service's log, presence.json.
"""
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HOME = Path.home()
COPILOT = Path(os.environ.get("COPILOT_HOME") or HOME / ".copilot")
ROOT = Path.cwd()
STAMP = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}) \[(\w+)\] (.*)$")
QUOTED = re.compile(r'"[^"]*"')
HOST_KEYS = ("xtension", "onsent", "anvas", "ermission", "bort", "ancel", "Session error", "Preparing SDK session", "sendMessage", "attached",
             "disconnect", "shutdown", "Evicting", "resume", "rpc", "RPC", "timed out", "imeout", "failed", "Failed", "rror")
HOST_SKIP = ("Full message received", "Tool started", "Tool completed", "MCP server", "Skill invoked", "Resolved system message", "Auto mode resolved")
WORDS = ("answer", "create", "steer", "queue", "say", "relay")  # record lines whose detail is the person's words: only the kind is shown
SKIP_TYPES = ("skill.", "subagent.", "session.usage", "model.", "assistant.message", "session.usage", "instruction.", "skill.context", "system.", "session.auto_mode", "session.model_change")
KEEP = {  # the facts shown for each event type (all scalar facts for a type not listed)
    "permission.requested": ("permissionRequest.kind", "permissionRequest.extensionName", "permissionRequest.toolName", "permissionMode"),
    "permission.completed": ("result.kind", "decisionSource"),
    "hook.start": ("hookType",), "hook.end": ("hookType", "success"),
    "tool.execution_start": ("toolName",), "tool.execution_complete": ("toolName", "success"),
    "assistant.turn_start": ("turnId",), "assistant.turn_end": ("turnId",), "user.message": ("delivery",), "abort": ("reason",),
    "session.start": ("startTime",), "session.resume": ("alreadyInUse", "sessionWasActive"), "session.shutdown": ("shutdownType",),
    "session.permissions_changed": ("allowAllPermissions",),
}
TEXT_KEYS = ("content", "prompt", "message", "transformedContent", "arguments", "input", "output", "fullCommandText", "commands", "intention", "invocationMessage")


def tidy(text):
    return str(text).replace(str(HOME), "~")


def args():
    rest = sys.argv[1:]
    if not rest or rest[0].startswith("--"):
        sys.exit(__doc__)
    prefix, task, day, start, end = rest.pop(0).lower(), "", datetime.now().strftime("%Y-%m-%d"), "", ""
    while rest:
        item = rest.pop(0)
        value = rest.pop(0) if rest else ""
        if item == "--task":
            task = value
        elif item == "--day":
            day = value
        elif item == "--from":
            start = value
        elif item == "--to":
            end = value
        else:
            sys.exit("unknown option %s\n%s" % (item, __doc__))
    now = datetime.now().astimezone()
    since = datetime.strptime(day + " " + start, "%Y-%m-%d %H:%M").astimezone() if start else now - timedelta(hours=2)
    until = datetime.strptime(day + " " + end, "%Y-%m-%d %H:%M").astimezone() if end else now
    return prefix, task, since, until


def utc(text):
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00")).astimezone()
    except (ValueError, TypeError):
        return None


def clock(at):
    return at.astimezone().strftime("%H:%M:%S.%f")[:12] if at else "?"


def scalars(data, depth=0):
    """The short facts of an event's data: kinds, names, results, never message text."""
    out = {}
    if not isinstance(data, dict) or depth > 2:
        return out
    for key, value in data.items():
        if key in TEXT_KEYS:
            continue
        if isinstance(value, dict):
            for inner, found in scalars(value, depth + 1).items():
                out[key + "." + inner] = found
        elif isinstance(value, (bool, int, float)) or (isinstance(value, str) and len(value) <= 60):
            out[key] = value
    return out


def sessions(prefix):
    folder = COPILOT / "session-state"
    return sorted(p for p in folder.glob(prefix + "*") if p.is_dir()) if folder.is_dir() else []


def part1(prefix, since, until):
    print("== Part 1: Copilot's events of session %s ==" % prefix)
    found = sessions(prefix)
    if not found:
        print("no session folder %s* under %s" % (prefix, tidy(COPILOT / "session-state")))
        return []
    ids = []
    for folder in found:
        ids.append(folder.name)
        path = folder / "events.jsonl"
        print("session", folder.name)
        shown = 0
        last = ["", 0]
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError as error:
            print("  cannot read:", error)
            continue
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            kind, at = str(row.get("type") or ""), utc(row.get("timestamp"))
            if not at or at < since or at > until or kind.startswith(SKIP_TYPES):
                continue
            data = row.get("data") or {}
            facts = scalars(data)
            if kind in ("hook.end", "tool.execution_complete") and facts.get("success") is not False:
                continue  # only a failed end is shown
            if kind == "assistant.turn_end" or (kind == "hook.start" and facts.get("hookType") == "postToolUse"):
                continue
            keep = KEEP.get(kind)
            facts = {k: v for k, v in facts.items() if keep is None or k in keep}
            text = " ".join("%s=%s" % (k.split(".")[-1], v) for k, v in facts.items())[:150]
            line = "%-26s %s" % (kind, text)
            if line == last[0]:
                last[1] += 1
                continue
            if last[1]:
                print("  %s  (x%d more)" % (" " * 12, last[1]))
            last[0], last[1] = line, 0
            print("  %s  %s" % (clock(at), line))
            shown += 1
            if shown >= 200:
                print("  ... (more not shown)")
                break
        if not shown:
            print("  no event in the window")
    return ids


def part2(ids, since, until):
    print("\n== Part 2: extension processes Copilot started for it ==")
    folder = COPILOT / "logs"
    hits = 0
    for path in sorted(folder.glob("process-*.log")) if folder.is_dir() else []:
        parts = path.stem.split("-")
        try:
            at = datetime.fromtimestamp(int(parts[1]) / 1000.0, timezone.utc).astimezone()
        except (IndexError, ValueError):
            continue
        if at < since - timedelta(minutes=5) or at > until:
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if not text.startswith("=== launch") or not any(sid in text[:3000] for sid in ids):
            continue
        hits += 1
        ended = datetime.fromtimestamp(path.stat().st_mtime).astimezone()
        print("-- pid %s  launched %s  last written %s" % (parts[2] if len(parts) > 2 else "?", clock(at), clock(ended)))
        for line in text.splitlines()[-25:]:
            print("   ", tidy(line)[:180])
    if not hits:
        print("no extension process log of this session in the window")


def host_logs():
    base = ROOT / ".harness" / "runtime" / "agent-host"
    return sorted(base.rglob("agenthost.log"), key=lambda p: p.stat().st_mtime) if base.is_dir() else []


def part3(ids, since, until):
    print("\n== Part 3: the agent host's log ==")
    shown = 0
    for path in host_logs():
        if datetime.fromtimestamp(path.stat().st_mtime).astimezone() < since:
            continue
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            match = STAMP.match(line)
            if not match:
                continue
            at = datetime.strptime(match.group(1), "%Y-%m-%d %H:%M:%S.%f").astimezone()
            body = match.group(3)
            if at < since or at > until or "[AgentHostTurnTiming]" in body or "[AgentHostFirstProgress]" in body:
                continue
            mine = any(sid in body for sid in ids)
            if body.split("] ", 1)[-1].startswith(HOST_SKIP):
                continue
            if not mine and not any(key in body for key in HOST_KEYS if key not in ("resume", "rpc", "RPC", "rror", "failed", "Failed")):
                continue
            if not mine and "Copilot:" in body:  # another chat's line
                continue
            for sid in ids:
                body = body.replace("[Copilot:%s] " % sid, "")
            print("  %s [%s] %s" % (clock(at), match.group(2)[:4], tidy(QUOTED.sub('"…"', body))[:200]))
            shown += 1
            if shown >= 150:
                print("  ... (more not shown)")
                return
    if not shown:
        print("no host line in the window")


def part4(prefix, task, since, until):
    print("\n== Part 4: the board's side ==")
    if task:
        folder = ROOT / ".workspace" / "sandbox" / "tasks" / task
        state = folder / ".task" / "task.json"
        try:
            events = json.loads(state.read_text(encoding="utf-8")).get("events") or []
        except (OSError, ValueError) as error:
            print("task record not read (%s): %s" % (tidy(state), error))
            events = []
        print("task record lines:")
        for item in events:
            at = utc(item.get("at"))
            if at and since <= at <= until:
                what = str(item.get("what"))
                print("  %s  %-14s %s" % (clock(at), what[:14], "" if what in WORDS else tidy(str(item.get("detail") or ""))[:170]))
        sent = folder / ".task" / "sent.jsonl"
        print("sends of the board to the chat:")
        try:
            for line in sent.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    item = json.loads(line)
                except ValueError:
                    continue
                at = utc(item.get("at"))
                if at and since <= at <= until:
                    print("  %s  %s" % (clock(at), item.get("kind")))
        except OSError:
            print("  none (no sent.jsonl)")
    else:
        print("(no --task: task record skipped)")
    log = ROOT / ".harness" / "runtime" / "logs" / "hookserve.jsonl"
    print("judging service, calls it read and did not judge:")
    count = 0
    try:
        for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                item = json.loads(line)
            except ValueError:
                continue
            at = utc(item.get("at")) or (datetime.fromtimestamp(item["t"]).astimezone() if isinstance(item.get("t"), (int, float)) else None)
            if at and since <= at <= until:
                facts = {k: v for k, v in scalars(item).items() if k not in ("nonce", "key", "mac")}
                print("  %s  %s" % (clock(at), json.dumps(facts, ensure_ascii=True)[:180]))
                count += 1
    except OSError:
        pass
    if not count:
        print("  none in the window")
    path = ROOT / ".harness" / "runtime" / "presence.json"
    print("presence.json (the extensions the board saw):")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        rows = sorted((data.get("sessions") or {}).items(), key=lambda kv: -(kv[1].get("since") or 0))
        for sid, item in rows:
            if sid.startswith(prefix) or rows.index((sid, item)) < 5:
                when = datetime.fromtimestamp(item.get("since") or 0).strftime("%H:%M:%S")
                print("  %s%s  %-9s since %s  pid %s  %s" % (sid[:8], " <-" if sid.startswith(prefix) else "   ", item.get("state"), when, item.get("pid", "-"), item.get("why", "")))
        if not any(sid.startswith(prefix) for sid, _ in rows):
            print("  %s: never connected to this board (not in the file)" % prefix)
    except (OSError, ValueError) as error:
        print("  not read:", error)


def main():
    prefix, task, since, until = args()
    print("consent-trace | python %s | %s | window %s - %s | folder %s" % (sys.version.split()[0], datetime.now().strftime("%Y-%m-%d %H:%M"),
                                                                      since.strftime("%m-%d %H:%M"), until.strftime("%m-%d %H:%M"), tidy(ROOT)))
    ids = part1(prefix, since, until)
    part2(ids, since, until)
    part3(ids, since, until)
    part4(prefix, task, since, until)


if __name__ == "__main__":
    main()
