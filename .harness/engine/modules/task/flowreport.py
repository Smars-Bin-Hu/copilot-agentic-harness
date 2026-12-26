"""The report of a flow: how the night went, by root cause, as one Markdown text for colleagues. It reads two neutral shapes and knows no server and no tracker:
the jobs of `sources.status` (each with its `connection` and `env`) and what the night's one task found (`flownight.read`). No model writes any of it.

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


def headed(text: str) -> List[Tuple[str, str]]:
    """(the words of each heading of the first two levels, the text under it with the deeper headings)."""
    out: List[Tuple[str, List[str]]] = []
    fenced = False
    for line in text.replace("\r\n", "\n").split("\n"):
        if _FENCE.match(line):
            fenced = not fenced
        heading = None if fenced else _HEADING.match(line)
        if heading and len(heading.group(1)) <= 2:
            out.append((heading.group(2).strip("* "), []))
        elif out:
            out[-1][1].append(line)
    return [(title, "\n".join(lines)) for title, lines in out]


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


def _facts(job: Dict[str, Any], state: str) -> str:
    """What the server says of one job that went wrong, on one line."""
    if state == "hold":
        return say("flows.report.held")
    out = []
    if job["failed"] or job["result"] in ("failed", "canceled"):
        out.append(say("flows.report.runs", failed=max(job["failed"], 1), runs=max(job["runs"], job["failed"], 1)))
        if job["step"]:
            out.append(say("flows.report.step", step=job["step"]))
    latest = {one: f"flows.report.latest.{one}" for one in ("failed", "canceled", "succeeded", "running")}.get(job["result"])
    if latest:
        out.append(say(latest, at=_at(job["at"])))
    if job["message"] and state == "bad":
        out.append(say("flows.report.error") + " " + code(job["message"]))
    return " ".join(out)


def _member(job: Dict[str, Any], state: str, link: str, above: str) -> str:
    """A line of a cause: the job, what became of it, and what it hangs on."""
    hangs = " " + say(f"flows.report.after.{link}", job=plain(above)) if link and above else ""
    return f"- **{plain(job['name'])}** ({_place(job)}): {_facts(job, state)}{hangs}"


def _cause(number: int, cause: Dict[str, Any]) -> str:
    names = {key_of(job): job["name"] for job, _state, _link in cause["jobs"]}
    above = cause.get("above") or {}
    out = [f"### {number}. {plain(cause['title'])}", "", *[_member(job, state, link, names.get(above.get(key_of(job), ""), "")) for job, state, link in cause["jobs"]]]
    for key in ("cause", "next"):
        out += ["", "**" + say(f"flows.report.{key}") + "**", "", quoted(cause[key]) if cause.get(key) else say("flows.report.unwritten")]
    return "\n".join(out)


def _table(jobs: List[Dict[str, Any]]) -> str:
    out = ["| " + " | ".join(say(f"flows.report.col.{one}") for one in ("job", "server", "result", "at", "time")) + " |", "| --- | --- | --- | --- | --- |"]
    for job in jobs:
        result = say(f"flows.result.{job['result']}") + (f" ({say('flows.report.earlier')})" if job["result"] not in ("failed", "canceled") and job["failed"] else "") \
            + (f" ({say('flows.report.disabled')})" if not job["enabled"] else "")
        out.append("| " + " | ".join([plain(job["name"]), _place(job), f"**{result}**" if job["result"] not in ("succeeded", "running") else result, _at(job["at"]) or "-", _long(job["seconds"]) if job["at"] else "-"]) + " |")
    return "\n".join(out)


def headline(night: Dict[str, Any]) -> Dict[str, int]:
    """The numbers of the first line, the same ones on the page and in the report: `causes`, `hit` (jobs those causes stopped), `loose` (trouble without a cause), `open`, `unseen`, `fine`, `idle`."""
    return {"causes": len(night["causes"]), "hit": sum(len(cause["jobs"]) for cause in night["causes"]), **{key: len(night[key]) for key in ("loose", "open", "unseen", "fine", "idle")}}


def counted(key: str, n: int, speak: Any = say) -> str:
    return speak(f"{key}.one" if n == 1 else key, n=n)


def render(title: str, jobs: List[Dict[str, Any]], night: Dict[str, Any], result: Dict[str, Any], since: float, until: float, layout: str = "") -> str:
    """The report. `night`: `flownight.grouped`. `result`: what the `investigate` step kept (`why`: the reason there is no whole analysis; `skipped`; `attached`). `layout`: the company's own text with the
    holes `{title}`, `{period}`, `{summary}`, `{causes}` and `{jobs}`; another hole stays as it is."""
    n = headline(night)
    parts = []
    if n["causes"]:
        parts.append("**" + counted("flows.report.n.causes", n["causes"]) + ", " + counted("flows.report.n.hit", n["hit"]) + "**")
    if n["loose"]:
        parts.append("**" + counted("flows.report.n.loose", n["loose"]) + "**")
    parts += [("**{}**" if key == "unseen" else "{}").format(counted(f"flows.report.n.{key}", n[key])) for key in ("unseen", "open", "fine", "idle") if n[key]]
    lines = [" · ".join(parts)]
    lines += [say("flows.report.unseen")] if n["unseen"] else []
    lines += [say("flows.report.wait")] if n["open"] else []
    lines += [say("flows.report.unchecked")] if n["causes"] else []
    lines += [say("flows.report.partly")] if n["causes"] and result.get("state") == "partly" else []
    body = [_cause(number, cause) for number, cause in enumerate(night["causes"], 1)]
    if night["loose"]:
        why, skipped = _why(result["why"]) if result.get("why") else "", result.get("skipped") or {}
        body.append("\n".join([f"### {say('flows.report.h.loose')}", "", *([why, ""] if why else []),
                                *[_member(job, state, "", "") + (" " + say("flows.report.skipped", why=plain(skipped[key_of(job)])) if skipped.get(key_of(job)) else "") for job, state in night["loose"]]]))
    if result.get("attached"):
        body.append(say("flows.report.attached", file=code(result["attached"])))
    stamp = "%Y-%m-%d %H:%M"
    values = {
        "title": plain(title), "period": say("flows.report.period", since=datetime.fromtimestamp(since).strftime(stamp), until=datetime.fromtimestamp(until).strftime(stamp)), "summary": "\n\n".join(lines),
        "causes": "\n\n".join(body) or say("flows.report.nofail"), "jobs": _table(jobs),
    }
    layout = layout.replace("\r\n", "\n") or f"# {{title}}\n\n{{period}}\n\n{{summary}}\n\n## {say('flows.report.h.causes')}\n\n{{causes}}\n\n## {say('flows.report.h.jobs')}\n\n{{jobs}}\n"
    return re.sub(r"\{(\w+)\}", lambda hole: values.get(hole.group(1), hole.group(0)), layout).strip() + "\n"


def key_of(job: Dict[str, Any]) -> str:
    return f"{job['connection']}|{job['name'].casefold()}"
