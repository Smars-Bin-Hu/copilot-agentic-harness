"""What Settings, Automation draws of the flows (`flowbox.py`): every word ready to show, in the board's language. A title, an item or an error came from a file or a server: the page shows it as plain text."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List

from core import sources
from core.messages import text as say

DOTS = {"done": "ok", "failed": "bad", "running": "hot"}


def _clock(stamp: float, today: str) -> str:
    moment = datetime.fromtimestamp(stamp)
    return moment.strftime("%H:%M" if moment.date().isoformat() == today else "%m-%d %H:%M")


def _where(view: Dict[str, Any]) -> str:
    return ", ".join(f"{one['label']} {one['item']}" for one in view["targets"])


def _state(view: Dict[str, Any], today: str) -> Dict[str, Any]:
    """The one line of the latest run: `{"dot", "words", "tip"}`."""
    run = view["run"]
    state = run.get("state")
    if not state:
        return {"dot": "ring", "words": say("flows.ui.never"), "tip": ""}
    if state == "running":
        return {"dot": "hot", "words": say("flows.ui.running"), "tip": ""}
    at = _clock(float(run.get("ended_at") or run.get("asked_at") or 0), today)
    if state == "failed":
        return {"dot": "bad", "words": say("flows.ui.failed", at=at, why=say(str(run.get("why") or ""), **(run.get("values") or {}))), "tip": str(run.get("detail") or "")}
    words = say("flows.ui.sent" if view["targets"] else "flows.ui.done", at=at)
    if run.get("open"):
        words += " " + say("flows.ui.open", n=len(run["open"]))
    return {"dot": "ok", "words": words, "tip": ""}


def _steps(view: Dict[str, Any]) -> List[Dict[str, str]]:
    run, out = view["run"], []
    ids = [one["id"] for one in view["steps"]]
    state = run.get("state")
    at = ids.index(run["step"]) if run.get("step") in ids else len(ids) if state == "done" else 0
    for number, one in enumerate(view["steps"]):
        dot = "ring" if not state or number > at else "ok" if number < at else DOTS[state]
        said = "flows.ui.step.todo" if dot == "ring" else f"flows.ui.step.{ {'ok': 'done', 'bad': 'failed', 'hot': 'running'}[dot]}"
        out.append({"name": say(f"flows.step.{one['kind']}"), "dot": dot, "tip": f"{one['use']} · {say(said)}"})
    return out


def full(box: Any) -> Dict[str, Any]:
    """The answer of `/api/flows`."""
    now = box.clock()
    settings = sources.settings(box.root)
    today = datetime.fromtimestamp(now).date().isoformat()
    endless = settings["from"] == settings["to"]
    out = []
    for view in box.page():
        on, changed, bad = view["allowed"] == "yes" and not view["why"], view["allowed"] == "changed", bool(view["why"])
        jobs = say("flows.ui.jobs.one" if view["jobs"] == 1 else "flows.ui.jobs", n=view["jobs"])
        when = say("flows.ui.endless") if endless else say("flows.ui.when", at=settings["to"])
        run = view["run"]
        acts = []
        if on and not view["busy"]:
            if run.get("state") == "failed":
                acts.append({"op": "again", "label": say("flows.ui.again"), "tip": say("flows.ui.again.tip")})
            acts.append({"op": "run", "label": say("flows.ui.run"), "tip": say("flows.ui.run.tip")})
        note = say(view["why"], **view["values"]) if bad else say("flows.ui.changed") if changed else "" if on or not view["targets"] else say("flows.ui.ask", where=_where(view))
        out.append({
            "name": view["name"], "title": view["title"], "on": on, "can": on or not bad, "label": say("flows.ui.pick", title=view["title"]), "line": "" if bad else f"{when} · {jobs}" + (f" → {_where(view)}" if view["targets"] else ""),
            "note": note, "hot": bad or changed, "state": _state(view, today) if run or on else None, "steps": _steps(view), "acts": acts, "running": run.get("state") == "running",
            "links": [{"label": say("flows.ui.link", where=f"{one['label']} {one['item']}"), "url": one["url"]} for one in view["targets"] if one["url"]],
        })
    return {"ok": True, "title": say("flows.ui.title"), "tip": say("flows.ui.title.tip"), "empty": "" if out else say("flows.ui.empty"), "flows": out}


def stopped(box: Any) -> List[str]:
    """A line for each allowed flow whose latest run stopped: for the event chip of the Super page, so that nobody has to open Settings to learn that a report did not go out."""
    return [say("flows.ui.stopped", name=name) for name, state in sorted(box.states().items()) if state.get("allowed") and (state.get("run") or {}).get("state") == "failed"]


def refusal(answer: Dict[str, Any]) -> Dict[str, Any]:
    return answer if answer["ok"] else dict(answer, text=say(answer["why"], **(answer.get("values") or {})))
