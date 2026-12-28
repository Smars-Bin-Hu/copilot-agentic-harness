"""What the Automation page draws of the flows (`flowbox.py`): every word and every place on the time axis ready to show, in the board's language. The page computes nothing.
A title, a job, an error or a cause came from a file, a server or an agent: the page shows them as text, or as the blocks of `mdtree`.

The night is one time axis by this computer's clock: a job's start is worked out from how long ago the server says it began, so the clocks need not agree."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

from core.messages import text as say

from . import eventbox, eventpage, flownight, flowreport, mdtree

DAYS = 7
TICKS = 6  # at most so many hours are written on the axis
LINKS = {flownight.KNOWN: "flows.ui.l.known", flownight.GUESS: "flows.ui.l.guess"}


def _clock(stamp: float) -> str:
    return datetime.fromtimestamp(stamp).strftime("%H:%M")


def _where(view: Dict[str, Any]) -> str:
    return ", ".join(f"{one['label']} {one['item']}" for one in view["targets"])


def _span(job: Dict[str, Any], state: str) -> Optional[Tuple[float, float]]:
    """When the job ran, or will: (begin, end). None: it did not, and nobody knows when it would."""
    seen = job["seen_at"]
    if state == flownight.WAIT:
        return seen + job["due_in"], seen + job["due_in"] + job["usual"]
    if not job["at"]:
        return None
    begin = seen - job["ago"]
    return (begin, max(seen, begin + job["usual"])) if job["result"] == "running" else (begin, begin + job["seconds"])


class Axis:
    """From the beginning of the night to the full hour after everything on it."""

    def __init__(self, since: float, spans: Sequence[Tuple[float, float]], now: float) -> None:
        self.since = since
        last = datetime.fromtimestamp(max([now, *(end for _begin, end in spans)]))
        full = last.replace(minute=0, second=0, microsecond=0)
        self.until = max((full if full == last else full + timedelta(hours=1)).timestamp(), since + 3600)

    def at(self, stamp: float) -> float:
        return round(100 * min(1.0, max(0.0, (stamp - self.since) / (self.until - self.since))), 2)

    def bar(self, begin: float, end: float, rest: bool = False) -> Dict[str, Any]:
        left = self.at(begin)
        return {"left": left, "width": round(self.at(end) - left, 2), "rest": rest}

    def ticks(self) -> List[Dict[str, Any]]:
        hours = (self.until - self.since) / 3600
        every = next((one for one in (1, 2, 3, 4, 6, 12) if hours / one <= TICKS), 24)
        first = datetime.fromtimestamp(self.since)
        moment = first.replace(minute=0, second=0, microsecond=0)
        moment = moment if moment == first else moment + timedelta(hours=1)
        out = []
        while moment.timestamp() < self.until:
            out.append({"left": self.at(moment.timestamp()), "label": moment.strftime("%H")})
            moment += timedelta(hours=every)
        return out


def _tip(job: Dict[str, Any], state: str, link: str) -> str:
    span = _span(job, state)
    when = ""
    if span and state == flownight.RUN:
        when = say("flows.ui.t.ends", begin=_clock(span[0]), end=_clock(span[1])) if job["usual"] else say("flows.ui.t.since", begin=_clock(span[0]))
    elif span:
        when = say("flows.ui.t.due", begin=_clock(span[0])) if state == flownight.WAIT else say("flows.ui.t.span", begin=_clock(span[0]), end=_clock(span[1]))
    return "\n".join(one for one in (job["name"], f"{job['connection']} · " + " · ".join(one for one in (say(f"flows.ui.s.{state}"), when) if one), say(LINKS[link]) if link else "", job["message"] if state == flownight.BAD else "") if one)


def _lane(axis: Axis, job: Dict[str, Any], state: str, link: str = "") -> Dict[str, Any]:
    span = _span(job, state)
    bars = []
    if span and state == flownight.RUN:
        bars = [axis.bar(span[0], job["seen_at"]), axis.bar(job["seen_at"], span[1], True)]
    elif span:
        bars = [axis.bar(*span)]
    return {"name": job["name"], "state": state, "link": link, "bars": bars, "tip": _tip(job, state, link)}


def _many(axis: Axis, key: str, found: Sequence[Tuple[Dict[str, Any], str]]) -> Dict[str, Any]:
    """Jobs that need nobody: one row, their bars run together, their names in the hover."""
    merged: List[List[float]] = []
    for begin, end in sorted(span for span in (_span(job, state) for job, state in found) if span):
        if merged and axis.at(begin) - axis.at(merged[-1][1]) < 0.4:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([begin, end])
    names = [job["name"] for job, _state in found]
    return {"name": say(f"flows.ui.n.{key}", n=len(found)), "state": "ok" if key == "fine" else "idle", "link": "", "bars": [axis.bar(*one) for one in merged], "tip": "\n".join(names[:40] + (["…"] if len(names) > 40 else [])), "many": True}


def _chart(view: Dict[str, Any], now: float) -> Optional[Dict[str, Any]]:
    seen = view["seen"]
    if not seen:
        return None
    night, result = seen["night"], seen["result"]
    everyone = [(job, state) for cause in night["causes"] for job, state, _link in cause["jobs"]] + [one for key in ("loose", "open", "unseen", "fine", "idle") for one in night[key]]
    today = datetime.fromtimestamp(now).date().isoformat() == view["run"]["day"]
    line = min(now, max(view["run"]["close"], view["run"]["until"])) if today else view["run"]["until"]
    axis = Axis(view["run"]["since"], [span for span in (_span(job, state) for job, state in everyone) if span], line)
    groups: List[Dict[str, Any]] = []
    for cause in night["causes"]:
        groups.append({"title": cause["title"], "quiet": False, "lanes": [_lane(axis, *one) for one in cause["jobs"]], "cause": mdtree.blocks_of(cause.get("cause") or say("flows.report.unwritten")), "next_title": say("flows.ui.next"),
                       "next": mdtree.blocks_of(cause.get("next") or ""), "task": result.get("task") or "", "task_label": say("flows.ui.task")})
    skipped = result.get("skipped") or {}
    if night["loose"]:
        lanes = [dict(lane, tip=lane["tip"] + ("\n" + skipped[flowreport.key_of(job)] if skipped.get(flowreport.key_of(job)) else "")) for lane, job in ((_lane(axis, job, state), job) for job, state in night["loose"])]
        groups.append({"title": say("flows.ui.g.loose") if result else "", "quiet": True, "lanes": lanes})
    for key, title in (("unseen", say("flows.ui.g.unseen")), ("open", "")):
        if night[key]:
            groups.append({"title": title, "quiet": True, "lanes": [_lane(axis, job, state) for job, state in night[key]]})
    rest = [_many(axis, key, night[key]) for key in ("fine", "idle") if night[key]]
    if rest:
        groups.append({"title": "", "quiet": True, "lanes": rest})
    return {"ticks": axis.ticks(), "now": axis.at(line), "now_tip": say("flows.ui.now", at=_clock(line)), "groups": groups}


def _head(view: Dict[str, Any], on: bool) -> Tuple[str, str]:
    """The one thing to know, and what qualifies it."""
    run, state = view["run"], view["run"].get("state")
    if not run or not (on or view["seen"]):
        where = _where(view)
        return (say("flows.ui.wait", at=view["on"]["at"]), "") if on else (say("flows.ui.first"), say("flows.ui.first.sub", where=where) if where else say("flows.ui.first.sub.none"))
    if not view["seen"]:
        return say("flows.ui.asking") if state == "running" else view["title"], ""
    night = view["seen"]["night"]
    n = flowreport.headline(night)
    everything = len(view["seen"]["jobs"])
    if state == "waiting":
        look = n["loose"] + n["hit"]
        return say("flows.ui.look.one" if look == 1 else "flows.ui.look", n=look, all=everything), say("flows.ui.look.sub")
    more = [say(f"flows.ui.{key}", n=n[key]) for key in ("loose", "unseen", "open") if n[key]]
    if n["causes"]:
        return flowreport.counted("flows.report.n.causes", n["causes"], say) + ", " + flowreport.counted("flows.ui.jobs", n["hit"], say), " · ".join(more)
    if n["loose"] or n["unseen"]:
        return more[0], " · ".join(more[1:])
    return say("flows.ui.fine.some" if n["open"] else "flows.ui.fine", n=n["fine"]), " · ".join(more)


def _days(view: Dict[str, Any], now: float) -> List[Dict[str, Any]]:
    today = datetime.fromtimestamp(now).date()
    out = []
    for back in range(DAYS - 1, -1, -1):
        day = (today - timedelta(days=back)).isoformat()
        one = view["days"].get(day)
        kind = "none" if one is None else "bad" if not one["fine"] else "open" if one.get("open") else "fine"
        what = [] if kind != "bad" else [flowreport.counted("flows.report.n.causes", one["causes"], say), flowreport.counted("flows.ui.jobs", one["hit"], say)] if one["causes"] else []
        what += [say(f"flows.ui.{key}", n=one[key]) for key in ("loose", "unseen", "open") if kind in ("bad", "open") and one.get(key)]
        out.append({"kind": kind, "today": not back, "tip": say(f"flows.ui.day.{kind}", day=day, what=", ".join(what))})
    return out


def _flow(view: Dict[str, Any], now: float) -> Dict[str, Any]:
    on, changed, bad = view["allowed"] == "yes" and not view["why"], view["allowed"] == "changed", bool(view["why"])
    run = view["run"]
    title, sub = _head(view, on)
    failed = on and run.get("state") == "failed"
    acts = []
    if on and not view["busy"]:
        acts = ([{"op": "again", "label": say("flows.ui.send" if run.get("sent_at") or view["seen"] else "flows.ui.again"), "tip": say("flows.ui.again.tip")}] if failed else []) + ([] if run.get("state") == "waiting" else [{"op": "run", "label": say("flows.ui.run"), "tip": say("flows.ui.run.tip")}])
    trouble = say(view["why"], **view["values"]) if bad else say("flows.ui.changed") if changed else ""
    if failed:
        plain = str(run["detail"]) if run.get("why") == "flows.why.post" and run.get("detail") else ""  # what the other system said is enough: the page shows where the report goes
        trouble = say("flows.ui.bad", why=plain or say(str(run.get("why") or ""), **(run.get("values") or {})) + (" " + str(run["detail"]) if run.get("detail") else ""))
    links = [{"label": one["item"], "tip": say("flows.ui.report.tip", where=f"{one['label']} {one['item']}"), "url": one["url"]} for one in view["targets"]]
    chart = _chart(view, now)
    return {
        "name": view["name"], "title": view["title"], "on": on, "can": on or not bad, "switch_tip": say("flows.ui.on.tip", at=view["on"].get("at", "")) if on else say("flows.ui.off.tip"),
        "head": title, "sub": sub, "trouble": trouble, "ask": "" if on or bad or not view["targets"] else say("flows.ui.ask", where=_where(view)), "looking": run.get("state") in ("running", "waiting"), "chart": chart,
        "report": next(({"label": say("flows.ui.report"), "tip": one["tip"], "url": one["url"]} for one in links if one["url"]), None) if run.get("sent_at") and not failed else None, "acts": acts,
        "foot": {"at": view["on"]["at"], "at_tip": say("flows.ui.at.tip"), "until": say("flows.ui.at.until", until=view["on"]["until"]) if view["on"].get("until") else "", "save": say("flows.ui.at.save"), "links": links,
                 "links_tip": say("flows.ui.where.tip"), "days": _days(view, now), "days_tip": say("flows.ui.days")} if view["on"] and (on or chart) else None,
    }


def full(box: Any) -> Dict[str, Any]:
    """The answer of `/api/flows`."""
    now = box.clock()
    out = [_flow(view, now) for view in box.page()]
    watches = eventpage.watch_blocks(_inbox(box))
    none = not out and not watches
    return {"ok": True, "title": say("flows.ui.title"), "back": say("flows.ui.back"), "empty": say("flows.ui.empty") if none else "", "empty_sub": say("flows.ui.empty.sub") if none else "", "flows": out,
            "watches": watches, "many": len(out) + len(watches) > 1}


def _inbox(box: Any) -> Any:
    """The event inbox of the board the flows run on, None without one."""
    found = getattr(getattr(box, "board", None), "eventbox", None)
    return found if isinstance(found, eventbox.EventBox) else None


def entry(box: Any) -> Dict[str, Any]:
    """The dot of the button in the top bar: red when an allowed flow stopped or a watched source does not answer, amber when the latest night of one had trouble and that is of today, or an event needs the person."""
    today = datetime.fromtimestamp(box.clock()).date().isoformat()
    lines, dot = [], ""
    for name, state in sorted(box.states().items()):
        if not state.get("allowed"):
            continue
        run = state.get("run") or {}
        if run.get("state") == "failed":
            lines.append(say("flows.ui.stopped", title=name))
            dot = "bad"
        elif not ((state.get("days") or {}).get(today) or {"fine": True})["fine"]:
            lines.append(say("flows.ui.entry.need"))
            dot = dot or "hot"
    watched = eventpage.dot(_inbox(box))
    dot = "bad" if "bad" in (dot, watched["dot"]) else dot or watched["dot"]
    return {"dot": dot, "tip": "\n".join([say("flows.ui.entry.tip"), *lines, *watched["lines"]])}


def refusal(answer: Dict[str, Any]) -> Dict[str, Any]:
    return answer if answer["ok"] else dict(answer, text=say(answer["why"], **(answer.get("values") or {})))
