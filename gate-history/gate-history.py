#!/usr/bin/env python3
"""gate-history: what the harness gate held or refused on this computer, grouped by kind of command. Python 3.9, standard library only, Windows and Mac.

    python gate-history.py [folder] [--days 7] [--top 15]      one screen: a line per kind of command, most frequent first
    python gate-history.py [folder] <number> [--days 7]        one kind: its original commands, tasks, reason, first and last time

`folder` is the harness folder (the one with `.harness` in it); default the current folder.

Source: the hook logs `.harness/runtime/logs/<surface>/<session>.jsonl` (one JSON object a line; `hook-errors.jsonl` is skipped). A held or refused call
is a `PreToolUse` line whose `decision` is `deny` or `ask`. Each file is read once, line by line; a file last changed before the window is not opened.
A line that mentions `deny` or `ask` but is not a JSON object with a readable `at` is a bad line: skipped and counted in the foot.
Task names come from `.workspace/sandbox/tasks/<task>/.task/task.json` (and `<task>/task.json`): its `session_id` and `sessions[].session_id`;\na session that served several tasks gives each call the task that took the session last before it.

It starts no process, writes no file and sends nothing anywhere.

Grouping: two calls are one kind when they have the same reason label and the same shape (see `shape`). Numbers are stable for the same data and
options: groups are sorted by count, then by last time (newest first), then by shape and label.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

COLS = 100
DOTS = "…"
CMD_CUT = 300
DETAIL_COMMANDS = 5

USAGE = "用法：gate-history.py [harness 文件夹] [编号] [--days N] [--top N]"

# --- reason labels -------------------------------------------------------------------------------------------------------------------------------
# `kind` is what the engine writes into the log for a refusal (the `facts` of its Decision; grep `"kind"` under .harness/engine/modules/gate and task).
KIND_LABELS = {
    "external-outbox": "写·等批准",        # a write to an outside system: the person approves it on the board first
    "external": "外部·等确认",             # an MCP tool of a tool pack that writes (ask) or destroys (deny)
    "external-unknown": "认不出",          # a subcommand of a known program the gate does not know
    "external-unseen": "认不出",           # a program, path or name the gate cannot see through
    "write-no-path": "认不出",             # a write tool call without a path
    "external-unpinned": "连接没对上",     # `harness as X` without naming X's server: it would reach another one
    "external-unlinked": "不是本任务的",   # writes an item (ticket ...) the task does not name
    "job-other-task": "不是本任务的",      # a job of another task
    "task-scope": "任务外",                # a file outside the task folder, or the person's own files
    "task-plan": "先写计划",
    "task-plan-req": "先写计划",
    "task-req-unclear": "需求没定",
    "task-subagent": "子 agent",
    "subagent": "子 agent",
    "external-subagent": "子 agent",
    "autorun-write": "自动运行",
    "autorun-plan": "自动运行",
    "autorun-call": "自动运行",
    "autorun-ask": "自动运行",
    "external-too-many": "等批准太多",
    "git-too-many": "等批准太多",
    "git-approval": "git",
    "secret": "秘密文件",
    "wrap": "要用 harness as",
    "dynamic-guardrail": "守护文件",
    "script-guardrail": "守护文件",
    "integrity": "守护文件",               # a guardrail file is not as accepted: the hook refuses everything
    "hookserve": "守护文件",               # asks the hook service or reads its key
    "chat-lock": "守护文件",               # would switch a chat to Allow all
    "external-blocked": "拒绝",
    "command-length": "命令太长",
    "target-unreadable": "配置读不了",
    "policy-unreadable": "配置读不了",
    "engine": "引擎出错",
    "super-agent": "super 只读",
    "ask-turn": "提问轮只读",
}
# No `kind`: the terminal rules of gate.json (ask: network, deletes, installs, git history; deny: dangerous commands) and the guardrail-path rules.
# Matched on the reason text, English and Chinese; the first hit wins.
TEXT_LABELS = (
    (re.compile(r"network|网络", re.I), "网络"),
    (re.compile(r"guardrail|守护", re.I), "守护文件"),
    (re.compile(r"\bgit\b", re.I), "git"),
    (re.compile(r"delet|删除", re.I), "删除"),
    (re.compile(r"install|安装", re.I), "安装"),
)


def label_of(row: Dict[str, Any]) -> str:
    """The short Chinese reason of one held or refused call. A `kind` this table does not know is shown as itself, never dropped."""
    kind = str(row.get("kind") or "")
    if kind:
        return KIND_LABELS.get(kind, kind)
    reason = str(row.get("reason") or "")
    for pattern, label in TEXT_LABELS:
        if pattern.search(reason):
            return label
    if row.get("external"):
        return "外部·等确认"
    return "等确认" if row.get("decision") == "ask" else "拒绝"


# --- shape ---------------------------------------------------------------------------------------------------------------------------------------
SEPARATORS = (";", "&&", "||", "|", "\n", "&")
HELPERS = {  # programs that only show or filter text: for an outside call, the segment that names the system's program is the first one not in here
    "echo", "printf", "cat", "grep", "egrep", "head", "tail", "sort", "uniq", "wc", "ls", "dir", "pwd", "type", "more", "less", "tee", "jq", "sed",
    "awk", "cut", "tr", "sleep", "true", "false", "test", "date", "write-host", "write-output", "select-object", "select-string", "out-string",
    "out-null", "out-file", "format-table", "format-list", "convertto-json", "convertfrom-json", "get-content", "findstr", "where-object",
    "foreach-object", "measure-object", "sort-object", "start-sleep",
}
CD = {"cd", "chdir", "pushd", "popd", "set-location", "sl"}
WORD = re.compile(r"^[a-z][a-z0-9_-]*$")  # a subcommand word: lower case, no dot, slash or quote
ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
PS_ASSIGN = re.compile(r"^\$[A-Za-z_][\w:]*(\[[^\]]*\])?")
REDIRECT = re.compile(r"^(\d*|&)>>?(&\d+)?")


def split_segments(command: str) -> List[List[Tuple[str, bool]]]:
    """Split a command line at ; && || | & and new lines outside quotes, into segments of tokens. A token is (text without its quotes, where its
    first quote was: -1 when it had none)."""
    segments: List[List[Tuple[str, int]]] = [[]]
    token: List[str] = []
    qpos, has_token, quote = -1, False, ""
    i, n = 0, len(command)

    def end_token() -> None:
        nonlocal token, qpos, has_token
        if has_token:
            segments[-1].append(("".join(token), qpos))
        token, qpos, has_token = [], -1, False

    while i < n:
        ch = command[i]
        if quote:
            if ch == quote:
                quote = ""
            elif ch == "\\" and quote == '"' and i + 1 < n and command[i + 1] in '"\\':
                i += 1
                token.append(command[i])
            else:
                token.append(ch)
            i += 1
            continue
        if ch in "\"'":
            if qpos < 0:
                qpos = len(token)
            quote, has_token = ch, True
            i += 1
            continue
        if ch in " \t\r":
            end_token()
            i += 1
            continue
        sep = next((s for s in SEPARATORS if command.startswith(s, i)), "")
        if sep and not (sep in ("&", "|") and token and token[-1] in "<>") and not (sep == "&" and i + 1 < n and command[i + 1] == ">"):
            end_token()
            if segments[-1]:
                segments.append([])
            i += len(sep)
            continue
        token.append(ch)
        has_token = True
        i += 1
    end_token()
    return [s for s in segments if s]


def _program(text: str) -> str:
    name = re.split(r"[\\/]", text)[-1].lower()
    return name[:-4] if name.endswith((".exe", ".cmd", ".bat")) else name


def _skipped(seg: List[Tuple[str, int]]) -> bool:
    """A segment that only moves (`cd …`) or only sets a variable (`X=…`, `$e = …`, `export X=…`, `set X=…`)."""
    first = seg[0][0]
    if _program(first) in CD:
        return True
    if ASSIGN.match(first) and len(seg) == 1:
        return True
    m = PS_ASSIGN.match(first)
    if m and (first[m.end():].startswith("=") or (m.end() == len(first) and len(seg) > 1 and seg[1][0].startswith("="))):
        return True
    return first.lower() in ("export", "set") and len(seg) > 1 and "=" in seg[1][0]


def _shape_tokens(seg: List[Tuple[str, int]]) -> List[str]:
    out: List[str] = []
    while seg and ASSIGN.match(seg[0][0]):  # `X=1 program …`: the assignment before the program goes
        seg = seg[1:]
    if seg and seg[0][0] == "&":  # PowerShell call operator
        seg = seg[1:]
    if not seg:
        return out
    prog = _program(seg[0][0])
    out.append(prog)
    rest = seg[1:]
    words = 3 if prog in HELPERS else 0  # a text helper has no subcommand: `cat a b` is `cat …`
    if prog == "harness" and len(rest) >= 3 and rest[0][0] == "as" and rest[2][0] == "--":  # `harness as <alias> -- <command>`: the alias is a value, the command has its own shape
        return out + ["as", DOTS, "--"] + _shape_tokens(rest[3:])
    pending_redirect = False
    for text, qpos in rest:
        quoted = qpos >= 0
        if pending_redirect:
            out.append(DOTS)
            pending_redirect = False
            continue
        m = REDIRECT.match(text) if not quoted else None
        if m:
            out.append(m.group(0))
            if len(text) > len(m.group(0)):
                out.append(DOTS)
            elif not m.group(2):
                pending_redirect = True
            continue
        if text.startswith("-") and len(text) > 1 and not re.match(r"^-\d", text):
            if "=" in text:
                out.append(text.split("=", 1)[0] + "=" + DOTS)
            elif quoted:  # a value glued to a flag in quotes: -s"|"
                out.append(text[:qpos] if qpos > 1 else text[:2])
                out.append(DOTS)
            else:
                out.append(text)
            words = 99
            continue
        if words < 3 and not quoted and WORD.match(text):
            out.append(text)
            words += 1
            continue
        words = 99
        out.append(DOTS)
    return out


def shape(command: str, external: Optional[Dict[str, Any]] = None) -> str:
    """What makes two commands "the same kind" for fixing the gate.

    The command is cut into segments at ; && || | & and new lines (outside quotes). Segments that only change folder (`cd …`) or only set a
    variable (`X=…`, `$e = …`) are dropped. One segment is kept: for a call to an outside system (`external` in the log) the first one whose program
    is not a text helper (echo, grep, head, Select-Object …), or the one whose program is the system's target; otherwise the first one.
    In that segment the program (file name only, lower case, no .exe) and up to three lower-case subcommand words right after it stay (none for a
    text helper); flag names stay;
    every value (a quoted string, a path, a number, SQL text, an address, a word after a flag) becomes `…`, and several `…` in a row are one.
    `harness as <alias> -- <command>` keeps `harness as … --` and the shape of the command after it.
    """
    segments = [s for s in split_segments(command or "") if not _skipped(s)]
    if not segments:
        return DOTS
    chosen = segments[0]
    if external:
        target = str(external.get("target") or "").lower()
        named = [s for s in segments if target and _program(s[0][0]) == target]
        useful = [s for s in segments if _program(s[0][0]) not in HELPERS]
        chosen = (named or useful or segments)[0]
    tokens = _shape_tokens(chosen)
    out: List[str] = []
    for t in tokens:
        if t == DOTS and out and out[-1] == DOTS:
            continue
        out.append(t)
    return " ".join(out) or DOTS


def call_shape(row: Dict[str, Any]) -> str:
    target = row.get("target") if isinstance(row.get("target"), dict) else {}
    command = str(target.get("command") or "")
    if command.strip():
        return shape(command, row.get("external") if isinstance(row.get("external"), dict) else None)
    tool = str(row.get("tool_name") or "?")
    return tool + (" " + DOTS if target.get("paths") else "")  # a file tool or an MCP tool: its name; the paths are values


def original(row: Dict[str, Any]) -> str:
    target = row.get("target") if isinstance(row.get("target"), dict) else {}
    command = str(target.get("command") or "")
    if command.strip():
        return command
    paths = target.get("paths") or []
    return " ".join([str(row.get("tool_name") or "?")] + [str(p) for p in paths])


# --- reading -------------------------------------------------------------------------------------------------------------------------------------
def parse_at(text: Any) -> Optional[datetime]:
    if not isinstance(text, str) or not text:
        return None
    try:
        at = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def log_files(root: Path) -> List[Path]:
    logs = root / ".harness" / "runtime" / "logs"
    found: List[Path] = []
    try:
        surfaces = sorted(p for p in logs.iterdir() if p.is_dir())
    except OSError:
        return found
    for surface in surfaces:
        try:
            found.extend(sorted(p for p in surface.iterdir() if p.suffix == ".jsonl" and p.name != "hook-errors.jsonl" and p.is_file()))
        except OSError:
            continue
    return found


def task_names(root: Path) -> Dict[str, List[Tuple[float, str]]]:
    """session id -> [(time the task took the session, task name)], oldest first, from every task.json of the task folders. One chat session can
    serve several tasks one after the other: a call belongs to the task that took its session last before the call (see `task_of`)."""
    names: Dict[str, List[Tuple[float, str]]] = {}
    tasks = root / ".workspace" / "sandbox" / "tasks"
    try:
        folders = sorted(p for p in tasks.iterdir() if p.is_dir())
    except OSError:
        return names
    for folder in folders:
        for path in (folder / ".task" / "task.json", folder / "task.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(data, dict):
                continue
            name = str(data.get("name") or folder.name)  # `task` holds the folder path, `name` the short name
            taken = [(s.get("session_id"), s.get("at")) for s in data.get("sessions") or [] if isinstance(s, dict)]
            taken.append((data.get("session_id"), data.get("created_at")))
            for sid, at in taken:
                if isinstance(sid, str) and sid:
                    when = parse_at(at)
                    names.setdefault(sid, []).append((when.timestamp() if when else 0.0, name))
            break
    for sid in names:
        names[sid] = sorted(set(names[sid]))
    return names


def read_held(root: Path, since: datetime) -> Tuple[List[Dict[str, Any]], int]:
    """Every held or refused call at or after `since`, and the number of bad lines."""
    rows: List[Dict[str, Any]] = []
    bad = 0
    cutoff = since.timestamp()
    for path in log_files(root):
        try:
            if path.stat().st_mtime < cutoff:
                continue
            handle = open(path, "r", encoding="utf-8", errors="replace")
        except OSError:
            continue
        with handle:
            for line in handle:
                if '"deny"' not in line and '"ask"' not in line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    bad += 1
                    continue
                if not isinstance(row, dict):
                    bad += 1
                    continue
                if row.get("event") != "PreToolUse" or row.get("decision") not in ("deny", "ask"):
                    continue
                at = parse_at(row.get("at"))
                if at is None:
                    bad += 1
                    continue
                if at < since:
                    continue
                row["_at"] = at
                rows.append(row)
    return rows, bad


# --- grouping ------------------------------------------------------------------------------------------------------------------------------------
def group(rows: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    groups: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for row in rows:
        key = (label_of(row), call_shape(row))
        g = groups.setdefault(key, {"label": key[0], "shape": key[1], "rows": []})
        g["rows"].append(row)
    out = []
    for g in groups.values():
        g["rows"].sort(key=lambda r: r["_at"], reverse=True)
        g["count"] = len(g["rows"])
        g["first"] = g["rows"][-1]["_at"]
        g["last"] = g["rows"][0]["_at"]
        out.append(g)
    out.sort(key=lambda g: (-g["count"], -g["last"].timestamp(), g["shape"], g["label"]))
    return out


# --- text ----------------------------------------------------------------------------------------------------------------------------------------
def cw(ch: str) -> int:
    if unicodedata.combining(ch):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F", "A") else 1  # ambiguous (… ·) counts 2: a CJK console draws it wide


def width(text: str) -> int:
    return sum(cw(ch) for ch in text)


def cut(text: str, cols: int) -> str:
    """Cut at `cols` display columns; a cut text ends in `...`."""
    if width(text) <= cols:
        return text
    out, used = [], 0
    for ch in text:
        if used + cw(ch) > cols - 3:
            break
        out.append(ch)
        used += cw(ch)
    return "".join(out) + "..."


def pad(text: str, cols: int, right: bool = False) -> str:
    gap = " " * max(0, cols - width(text))
    return gap + text if right else text + gap


def one_line(text: str) -> str:
    return " ".join(part.strip() for part in text.splitlines() if part.strip()) if "\n" in text else text


def local(at: datetime, fmt: str = "%m-%d %H:%M") -> str:
    return at.astimezone().strftime(fmt)


def first_sentence(text: str) -> str:
    text = one_line(text or "").strip()
    m = re.search(r"(?<=[.!?])\s|(?<=[。！？])", text)
    return cut(text[: m.start()] if m else text, CMD_CUT)


def task_of(row: Dict[str, Any], names: Dict[str, List[Tuple[float, str]]]) -> str:
    """The task of a call: the one that took its session last at or before the call (else the first one); a session no task.json names gives the
    log's own `task`, else the first 8 characters of the session id."""
    sid = str(row.get("session_id") or "")
    if sid in names:
        at = row["_at"].timestamp() if isinstance(row.get("_at"), datetime) else float("inf")
        before = [name for when, name in names[sid] if when <= at]
        return before[-1] if before else names[sid][0][1]
    if isinstance(row.get("task"), str) and row["task"]:
        return row["task"]
    return sid[:8] or "?"


def render_list(groups: List[Dict[str, Any]], since: datetime, now: datetime, top: int, bad: int, days: int) -> List[str]:
    total = sum(g["count"] for g in groups)
    lines = [f"gate 扣住或拒绝的调用  {local(since, '%m-%d')} ~ {local(now, '%m-%d')}（{days} 天）：{total} 次，{len(groups)} 种"]
    if not groups:
        lines.append("（这段时间里没有）")
    shown = groups[:top]
    num_w = len(f"#{len(shown)}") if shown else 2
    count_w = max([len(str(g["count"])) for g in shown] + [1])
    label_w = max([width(g["label"]) for g in shown] + [4])
    shape_w = COLS - num_w - count_w - label_w - 11 - 4 * 2
    for i, g in enumerate(shown, 1):
        lines.append("  ".join([pad(f"#{i}", num_w), pad(cut(g["shape"], shape_w), shape_w), pad(str(g["count"]), count_w, True),
                                pad(g["label"], label_w), local(g["last"])]))
    foot = []
    if len(groups) > len(shown):
        foot.append(f"还有 {len(groups) - len(shown)} 种没列出（--top {len(groups)} 全列）")
    if bad:
        foot.append(f"跳过 {bad} 行坏记录")
    if shown:
        foot.append("看一种：gate-history <编号>，例如 gate-history 1")
    lines.append("；".join(foot) if foot else "")
    return [l.rstrip() for l in lines]


def render_one(number: int, groups: List[Dict[str, Any]], names: Dict[str, List[Tuple[float, str]]], bad: int) -> List[str]:
    if number < 1 or number > len(groups):
        return [f"没有 #{number}：这段时间里一共 {len(groups)} 种（编号见不带编号运行的那一屏，--days 要一样）"]
    g = groups[number - 1]
    lines = [cut(f"#{number}  {g['shape']}", COLS), f"原因：{g['label']}    {g['count']} 次    第一次 {local(g['first'])}    最后一次 {local(g['last'])}"]
    lines.append(cut("原话：" + first_sentence(str(g["rows"][0].get("reason") or "")), COLS * 3))
    tasks: Dict[str, int] = {}
    for row in g["rows"]:
        name = task_of(row, names)
        tasks[name] = tasks.get(name, 0) + 1
    lines.append(cut("任务：" + "，".join(f"{n} ×{c}" for n, c in sorted(tasks.items(), key=lambda kv: (-kv[1], kv[0]))), COLS * 2))
    seen: Dict[str, int] = {}
    order: List[Tuple[str, Dict[str, Any]]] = []
    for row in g["rows"]:  # newest first; the same command twice is one line with its count
        text = original(row)
        if text not in seen:
            order.append((text, row))
            seen[text] = 0
        seen[text] += 1
    lines.append(f"命令（最新的在前，最多 {DETAIL_COMMANDS} 条不同的）：")
    for text, row in order[:DETAIL_COMMANDS]:
        times = f"（×{seen[text]}）" if seen[text] > 1 else ""
        lines.append(f"- {local(row['_at'])} {cut(one_line(text), CMD_CUT)}{times}")
    if len(order) > DETAIL_COMMANDS:
        lines.append(f"  另有 {len(order) - DETAIL_COMMANDS} 条不同的没列出")
    if bad:
        lines.append(f"跳过 {bad} 行坏记录")
    return lines


# --- main ----------------------------------------------------------------------------------------------------------------------------------------
def parse_args(args: List[str]) -> Tuple[Optional[Dict[str, Any]], str]:
    opts: Dict[str, Any] = {"folder": "", "number": None, "days": 7, "top": 15, "help": False}
    i = 0
    while i < len(args):
        a = args[i]
        if a in ("-h", "--help"):
            opts["help"] = True
        elif a in ("--days", "--top"):
            if i + 1 >= len(args) or not args[i + 1].isdigit() or int(args[i + 1]) < 1:
                return None, f"{a} 后面要一个正整数"
            opts[a[2:]] = int(args[i + 1])
            i += 1
        elif a.lstrip("#").isdigit() and opts["number"] is None:
            opts["number"] = int(a.lstrip("#"))
        elif a and not a.startswith("-") and not opts["folder"]:
            opts["folder"] = a
        elif a:
            return None, f"看不懂：{a}"
        i += 1
    return opts, ""


def run(root: Path, number: Optional[int], days: int, top: int, now: Optional[datetime] = None) -> List[str]:
    now = now or datetime.now(timezone.utc)
    since = now - timedelta(days=days)
    rows, bad = read_held(root, since)
    groups = group(rows)
    if number is not None:
        return render_one(number, groups, task_names(root), bad)
    return render_list(groups, since, now, top, bad, days)


def main(argv: Optional[List[str]] = None) -> int:
    opts, error = parse_args(list(sys.argv[1:] if argv is None else argv))
    if opts is None:
        print(f"{error}\n{USAGE}", file=sys.stderr)
        return 2
    if opts["help"]:
        print(__doc__)
        return 0
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass
    root = Path(opts["folder"] or ".").expanduser().resolve()
    if not (root / ".harness").is_dir():
        print(f"不是 harness 文件夹（里面没有 .harness）：{root}\n{USAGE}", file=sys.stderr)
        return 2
    print("\n".join(run(root, opts["number"], opts["days"], opts["top"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
