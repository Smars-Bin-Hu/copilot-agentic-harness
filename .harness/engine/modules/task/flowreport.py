"""The report of a flow: how the jobs went and what the night's tasks found, as one Markdown text for colleagues. It reads two neutral shapes and knows no server and no tracker:
the jobs of `sources.status` (each with its `connection` and `env`) and the causes of `EventBox.cause_of`. No model writes any of it.

Everything here comes from outside (a job's name, its error, what an agent wrote): names and errors are escaped, the agent's sections keep their Markdown but no HTML, no picture and no
mention, and the whole text goes through `core.redact` once more before it leaves (`flowbox`). The words are English whatever the board speaks: its readers are not this board's person."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Dict, List, Tuple

from core import messages

SECTIONS = {"cause": "root cause", "next": "next steps"}  # what the report takes from RCA.md (the skills of the packs write these headings)
SECTION_CHARS = 4000
ERROR_CHARS = 500
PARTS = ("title", "period", "summary", "failures", "jobs")
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_FENCE = re.compile(r"^\s*(```|~~~)")


def say(key: str, /, **values: Any) -> str:
    template = messages.table("en").get(key)
    return template.format(**values) if template is not None else key


def plain(value: Any) -> str:
    """A name or a word of the server in Markdown: shown as written, on one line."""
    return re.sub(r"([\\`*_\[\]<>|#@~!&])", r"\\\1", " ".join(str(value or "").split()))


def code(value: Any, size: int = ERROR_CHARS) -> str:
    """A text of the server as code on one line."""
    flat = " ".join(str(value or "").replace("`", "'").split())
    return "`" + (flat[: size - 1] + "…" if len(flat) > size else flat) + "`" if flat else ""


def sections(text: str) -> Dict[str, str]:
    """The sections of an RCA.md the report takes, by `SECTIONS`; one that is not there, or empty, is left out."""
    found: Dict[str, List[str]] = {}
    current, level, fenced = "", 0, False
    for line in text.replace("\r\n", "\n").split("\n"):
        if _FENCE.match(line):
            fenced = not fenced
        heading = None if fenced else _HEADING.match(line)
        if heading and (not current or len(heading.group(1)) <= level):
            name = re.sub(r"^[\d.\s]+", "", heading.group(2)).strip("*: ").casefold()
            current = next((key for key, words in SECTIONS.items() if words == name and key not in found), "")
            level = len(heading.group(1))
            if current:
                found[current] = []
            continue
        if current:
            found[current].append(line)
    return {key: text for key, text in ((key, "\n".join(lines).strip()) for key, lines in found.items()) if text}


def quoted(text: str) -> str:
    """A section an agent wrote, inside the report: its headings become bold lines, its HTML and mentions plain text, its pictures links. Cut at a line, and it says so."""
    if len(text) > SECTION_CHARS:
        text = text[:SECTION_CHARS].rsplit("\n", 1)[0].rstrip()
        cut = "\n\n" + say("flows.report.cut")
    else:
        cut = ""
    out, fenced = [], False
    for line in text.split("\n"):
        if _FENCE.match(line):
            fenced = not fenced
        elif not fenced:
            heading = _HEADING.match(line)
            line = f"**{heading.group(2)}**" if heading else line
            line = "".join(part if at % 2 else part.replace("<", "&lt;").replace("![", "[") for at, part in enumerate(re.split(r"(`[^`]*`)", line)))
        out.append(line)
    if fenced:
        out.append("```")
    return "\n".join(out) + cut


def _why(code: str) -> str:
    """Why a failure has no root cause, for colleagues: not the words of the board's own list, which speak of its buttons."""
    key = f"flows.none.{code}"
    return say(key if key in messages.table("en") else "flows.none.other")


def _long(seconds: int) -> str:
    hours, rest = divmod(max(0, int(seconds)), 3600)
    minutes, left = divmod(rest, 60)
    return f"{hours} h {minutes:02d} min" if hours else f"{minutes} min {left:02d} s" if minutes else f"{left} s"


def _at(text: str) -> str:
    return str(text or "")[:16].replace("T", " ")


def _place(job: Dict[str, Any]) -> str:
    return plain(job["connection"]) + (f", {plain(str(job['env']).upper())}" if job.get("env") else "")


def failed(job: Dict[str, Any]) -> bool:
    """Did it fail in the period, also when a later run went well?"""
    return job["result"] in ("failed", "canceled") or job["failed"] > 0


def _failure(number: int, job: Dict[str, Any], cause: Dict[str, Any]) -> str:
    out = [f"### {number}. {plain(job['name'])} ({_place(job)})", ""]
    facts = [say("flows.report.runs", failed=max(job["failed"], 1), runs=max(job["runs"], job["failed"], 1))]
    if job["step"]:
        facts.append(say("flows.report.step", step=job["step"]))
    latest = {"failed": "flows.report.latest.failed", "canceled": "flows.report.latest.canceled", "succeeded": "flows.report.latest.succeeded", "running": "flows.report.latest.running"}.get(job["result"])
    if latest:
        facts.append(say(latest, at=_at(job["at"])))
    out.append(" ".join(facts))
    if job["message"]:
        out += ["", say("flows.report.error") + " " + code(job["message"])]
    state, taken = cause.get("state") or "none", cause.get("sections") or {}
    if state == "open":
        out += ["", "**" + say("flows.report.cause") + "**", "", say("flows.report.open")]
        return "\n".join(out)
    if state == "none":
        out += ["", "**" + say("flows.report.cause") + "**", "", say("flows.report.none", why=_why(cause.get("why") or "no_event"))]
        return "\n".join(out)
    if state == "partly":
        out += ["", say("flows.report.partly")]
    if state == "earlier":
        same = str(cause.get("step") or "") == str(job["step"] or "")
        out += ["", say("flows.report.before.same" if same else "flows.report.before.other", day=cause.get("day") or "?", step=cause.get("step") or "?")]
    for key in ("cause", "next"):
        out += ["", "**" + say(f"flows.report.{key}") + "**", "", quoted(taken[key]) if taken.get(key) else say("flows.report.unwritten")]
    if cause.get("attached"):
        out += ["", say("flows.report.attached", file=code(cause["attached"]))]
    return "\n".join(out)


def _table(jobs: List[Dict[str, Any]]) -> str:
    out = ["| " + " | ".join(say(f"flows.report.col.{one}") for one in ("job", "server", "result", "at", "time")) + " |", "| --- | --- | --- | --- | --- |"]
    for job in jobs:
        result = say(f"flows.result.{job['result']}") + (f" ({say('flows.report.earlier')})" if job["result"] not in ("failed", "canceled") and job["failed"] else "") \
            + (f" ({say('flows.report.disabled')})" if not job["enabled"] else "")
        out.append("| " + " | ".join([plain(job["name"]), _place(job), f"**{result}**" if job["result"] not in ("succeeded", "running") else result, _at(job["at"]) or "-", _long(job["seconds"]) if job["at"] else "-"]) + " |")
    return "\n".join(out)


def counts(jobs: List[Dict[str, Any]]) -> List[Tuple[str, int]]:
    """How many jobs came out how, the bad ones first; a job is counted once, by its latest run."""
    order = ("failed", "canceled", "unknown", "missing", "not_run", "running", "succeeded")
    return [(result, n) for result, n in ((one, sum(1 for job in jobs if job["result"] == one)) for one in order) if n]


def render(title: str, jobs: List[Dict[str, Any]], causes: Dict[str, Dict[str, Any]], since: float, until: float, layout: str = "") -> str:
    """The report. `causes`: by `key_of(job)`. `layout`: the company's own text with the holes `{title}`, `{period}`, `{summary}`, `{failures}` and `{jobs}`; another hole stays as it is."""
    bad = [job for job in jobs if failed(job)]
    lines = [" · ".join(f"**{n} {say('flows.result.' + result)}**" if result != "succeeded" else f"{n} {say('flows.result.succeeded')}" for result, n in counts(jobs))]
    recovered = sum(1 for job in bad if job["result"] not in ("failed", "canceled"))
    if recovered:
        lines.append(say("flows.report.recovered", n=recovered))
    if any(job["result"] in ("unknown", "missing") for job in jobs):
        lines.append(say("flows.report.unseen"))
    if any((causes.get(key_of(job)) or {}).get("state") in ("found", "partly", "earlier") for job in bad):
        lines.append(say("flows.report.unchecked"))
    stamp = "%Y-%m-%d %H:%M"
    values = {
        "title": plain(title), "period": say("flows.report.period", since=datetime.fromtimestamp(since).strftime(stamp), until=datetime.fromtimestamp(until).strftime(stamp)), "summary": "\n\n".join(lines),
        "failures": "\n\n".join(_failure(number, job, causes.get(key_of(job)) or {}) for number, job in enumerate(bad, 1)) or say("flows.report.nofail"), "jobs": _table(jobs),
    }
    layout = layout.replace("\r\n", "\n") or f"# {{title}}\n\n{{period}}\n\n{{summary}}\n\n## {say('flows.report.h.failures')}\n\n{{failures}}\n\n## {say('flows.report.h.jobs')}\n\n{{jobs}}\n"
    return re.sub(r"\{(\w+)\}", lambda hole: values.get(hole.group(1), hole.group(0)), layout).strip() + "\n"


def key_of(job: Dict[str, Any]) -> str:
    return f"{job['connection']}|{job['name'].casefold()}"
