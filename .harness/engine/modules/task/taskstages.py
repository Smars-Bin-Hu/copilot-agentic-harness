"""The stage ribbon of a task (M32): the steps its kind has, which are done, which is the one now, and the reviewer's checks.

Worked out from the files and the state each time, nothing is kept. So a task that starts over (the requirement changed and
the plan is asked for again, a new round after a write-back) falls back to the right step by itself.

  qa                    no ribbon
  rca, design, other    doing, done (done = the task is closed)
  dev, kb               requirement, plan, developing, write-back, done
  fix                   the same without the requirement (2026-12-14): a fix has no REQ.md
                        developing: from the approved plan to the approved write-back; done: the write-back is made
                        DEV/ holds only DEV/_server/ (1.6.110): requirement, plan, developing, apply, done
                        developing ends when the run is handed over; apply, when its result is recorded; done, when the task is closed
                        apply is named by where it was applied (`Apply to DEV`, 1.7.9): the person may run it, or the agent through the gate; nothing is promoted
  test                  guide, one step per environment of TEST-GUIDE.md (IST when it names none: the first after DEV, 2026-12-13), done
                        a section `## Optional: UAT` is no step: the person runs it if they want, and it holds nothing
                        an environment is done when its results file holds `Verdict for <env>: PASS`, or `skipped` (2026-12-21) when the delivery's `--skipped "<ENV>: <why>"` names it and it has no verdict:
                        not a pass, not open
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from core import filecache, messages, tasks

SIMPLE = ("rca", "design", "other")
WRITES_BACK = tasks.WRITES_BACK
DEFAULT_ENVS = ("IST",)  # 2026-12-13: one environment by default; DEV is the development task's own self-test, the users' test is an optional section
GUIDE = "TEST-GUIDE.md"
ENV_HEADING = re.compile(r"^##\s+([A-Za-z][A-Za-z0-9_-]{0,11})\s*$", re.MULTILINE)  # `## IST`; the template's `## <IST>` and `## Optional: UAT` are not one
SKIP_LINE = re.compile(r"^\s*`?([A-Za-z][A-Za-z0-9_-]{0,39})`?\s*[:\uff1a]\s*(\S.*)$")  # a `--skipped "<ENV>: <why>"` line of the delivery
VERDICT = re.compile(r"Verdict for[^:\n]*:\s*\**\s*(PASS|FAIL|NEEDS MORE)", re.IGNORECASE)


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, **values)


def read(path: Path) -> str:
    try:
        return filecache.read_text(path, "utf-8-sig", "replace")  # 1.8.25: read again only when it changed
    except OSError:
        return ""


def steps_of(names: List[Dict[str, str]], finished: List[bool], flags: Dict[int, str]) -> Dict[str, Any]:
    """Every step before the first one that is not finished is done; that one is now; the rest are to come."""
    at = next((index for index, ok in enumerate(finished) if not ok), len(finished) - 1)
    out = []
    for index, name in enumerate(names):
        state = "done" if finished[index] and index <= at else "now" if index == at else "todo"
        out.append({**name, "state": state, "flag": flags.get(index, "") if state == "now" else ""})
    return {"steps": out, "at": at}


def write_back(root: Path, task: str, data: Dict[str, Any]) -> Dict[str, Any]:
    from . import task as task_ops

    promote = data.get("promote") or {}
    done = promote.get("state") == "done"
    approved = done or "approved_plan_sha256" in promote
    planned = tasks.plan_approved(root, task, data)
    if not approved and promote.get("state", "none") in ("none", "dry_run") and not data.get("deletes") and tasks.by_hand_only(root, task):
        return by_hand(root, task, data, planned)
    finished = [task_ops.req_state(root, task) == "confirmed" or planned or approved, planned, approved, done, done]
    flags = {3: "partial"} if promote.get("state") == "partial" else {}
    return ribbon(data, [{"id": name} for name in ("requirement", "plan", "developing", "writeback", "done")], finished, flags)


def ribbon(data: Dict[str, Any], names: List[Dict[str, str]], finished: List[bool], flags: Dict[int, str]) -> Dict[str, Any]:
    """`steps_of` for a task that writes back. A fix has no requirement step (2026-12-14): the first name goes, and the ribbon starts at the plan."""
    if data.get("kind") in tasks.NO_REQ_KINDS:
        return steps_of(names[1:], finished[1:], {index - 1: flag for index, flag in flags.items() if index > 0})
    return steps_of(names, finished, flags)


def ahead_of_plan(root: Path, task: str, data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Calls that changed an environment before the plan was approved (1.8.10): every noted call that is not a read, made before the last approval of the
    plan, or while there is none. `[{env, n}]`, in the order met. The person approved each one; the plan step only shows that the environment is ahead of it."""
    from core import calls

    approved = str((data.get("plan") or {}).get("approved_at") or "") if tasks.plan_approved(root, task, data) else ""
    counts: Dict[str, int] = {}
    for item in calls.read(root, task):
        if str(item.get("verb") or "read") == "read" or (approved and str(item.get("at") or "") >= approved):
            continue
        env = str(item.get("env") or "?").upper()
        counts[env] = counts.get(env, 0) + 1
    return [{"env": env, "n": n} for env, n in counts.items()]


def mark_ahead(root: Path, task: str, data: Dict[str, Any], found: Dict[str, Any]) -> None:
    ahead = ahead_of_plan(root, task, data)
    for step in found["steps"] if ahead else []:
        if step["id"] == "plan":
            step["ahead"] = ahead


def by_hand(root: Path, task: str, data: Dict[str, Any], planned: bool) -> Dict[str, Any]:
    """The ribbon of a task whose result is a script run on a server: a run recorded after the plan was approved ends that step."""
    from . import task as task_ops

    events = [event for event in data.get("events") or [] if isinstance(event, dict)]
    last_plan = max((index for index, event in enumerate(events) if event.get("what") == "approve-plan"), default=-1)
    later = [str(event.get("what", "")) for event in events[last_plan + 1:]] if last_plan >= 0 else []
    ran = "run-record" in later
    handed = ran or bool(data.get("handoff")) or "handoff" in later
    closed = data.get("status") == "closed"
    finished = [task_ops.req_state(root, task) == "confirmed" or planned or ran, planned, handed or closed, ran or closed, closed]
    envs: List[str] = []  # where the result was applied: the environments of the runs recorded after the plan (`DEV run 4 E4 by the agent`), else the one handed over
    for event in events[last_plan + 1:] if last_plan >= 0 else []:
        if event.get("what") == "run-record":
            env = str(event.get("detail", "")).split(" ", 1)[0].upper()
            if env and env not in envs:
                envs.append(env)
    handoff = data.get("handoff") if isinstance(data.get("handoff"), dict) else {}
    if not envs and handoff.get("env"):
        envs.append(str(handoff["env"]).upper())
    apply = {"id": "byhand", "label": say("stage.byhand.to", envs=", ".join(envs))} if envs else {"id": "byhand"}
    return ribbon(data, [{"id": "requirement"}, {"id": "plan"}, {"id": "developing"}, apply, {"id": "done"}], finished, {})


def verdicts_in(text: str) -> List[str]:
    """Every `Verdict for <environment>: X` line of a results file, in order, outside code blocks: what the user pasted (it is in a code block) cannot say it."""
    kept: List[str] = []
    fence = ""
    for line in text.splitlines():
        stripped = line.strip()
        if fence:
            if stripped.startswith(fence) and not stripped.strip("`"):
                fence = ""
            continue
        opening = re.match(r"^(`{3,})", stripped)
        if opening:
            fence = opening.group(1)
            continue
        kept.append(line)
    return [word.upper() for word in VERDICT.findall("\n".join(kept))]


def env_of(stem: str, envs: List[str]) -> str:
    """The environment a results file belongs to: `results-IST.md` is IST's; `results-IST-run2.md` is IST's too, unless the guide has an environment `IST-RUN2`."""
    name = stem[len("results-"):].upper()
    exact = [env for env in envs if env.upper() == name]
    if exact:
        return exact[0].upper()
    near = [env for env in envs if name.startswith(env.upper() + "-") or name.startswith(env.upper() + "_")]
    return max(near, key=len).upper() if near else ""


def test_results(root: Path, task: str) -> tuple:
    """What a test task holds: the text of TEST-GUIDE.md, its environments (the `## IST` headings, else `DEFAULT_ENVS`) and, for each environment
    that has a results file with a verdict, `{ENV: (verdict, path)}`. The verdict of a file is the last `Verdict for ...` line in it (a new run goes at
    the end); of several files of one environment, the one written last counts."""
    folder = tasks.task_dir(root, task)
    guide = read(folder / GUIDE)
    envs = list(dict.fromkeys(ENV_HEADING.findall(guide))) or list(DEFAULT_ENVS)
    found: Dict[str, tuple] = {}
    newest: Dict[str, float] = {}
    for path in sorted((folder / "TEST").glob("results-*.md")) if (folder / "TEST").is_dir() else []:
        verdicts = verdicts_in(read(path))
        env = env_of(path.stem, envs)
        if not verdicts or not env:
            continue
        stamp = path.stat().st_mtime
        if env not in found or stamp >= newest[env]:
            found[env], newest[env] = (verdicts[-1], path), stamp
    return guide, envs, found


def guide_parts(guide: str, envs: List[str]) -> Dict[str, str]:
    """Each environment's part of the guide, `{ENV: text}`: from its `## ENV` heading to the next `## ` heading of any kind (`## Optional: UAT` ends it too). An environment with no heading has no part."""
    found: Dict[str, str] = {}
    names = {env.upper() for env in envs}
    at = None
    for line in guide.splitlines():
        heading = ENV_HEADING.match(line)
        if heading and heading.group(1).upper() in names:
            at = heading.group(1).upper()
            found[at] = ""
        elif line.startswith("## "):
            at = None
        elif at:
            found[at] += line + "\n"
    return found


def skipped(data: Dict[str, Any], envs: List[str], results: Dict[str, tuple]) -> Dict[str, str]:
    """`{ENV: why}` for each environment of the guide the user skipped (2026-12-21): a `--skipped "<ENV>: <why>"` line of the delivery, which `accept.deliver` keeps in `deliver` (or in `deliver_taken` while the person's
    message has it aside). An environment with a recorded verdict is not skipped: a run happened."""
    held = data.get("deliver") if isinstance(data.get("deliver"), dict) else (data.get("deliver_taken") or {}).get("deliver") if isinstance(data.get("deliver_taken"), dict) else None
    names = {env.upper() for env in envs} - set(results)
    found = (SKIP_LINE.match(str(line)) for line in (held.get("skipped") or [] if isinstance(held, dict) else []))
    return {match.group(1).upper(): match.group(2).strip() for match in found if match and match.group(1).upper() in names}


def cases_skipped(guide: str) -> List[str]:
    """The cases the user skipped by word (2026-12-21): the list lines under `## Not tested` of the guide that say `skipped` and `the user said so`.
    Bounded: one pass over the lines of that section, 50 at most."""
    found, inside = [], False
    for line in guide.splitlines():
        if line.startswith("## "):
            inside = line[3:].strip().lower() == "not tested"
        elif inside and line.lstrip()[:2] in ("- ", "* ") and "skipped" in line.lower() and "user said so" in line.lower():
            found.append(line.lstrip()[2:].strip()[:300])
            if len(found) == 50:
                break
    return found


def env_files(root: Path, task: str, envs: List[str]) -> Dict[str, List[Path]]:
    """Every results file of each environment, `{ENV: [paths]}` (a file with no verdict line is listed too)."""
    folder = tasks.task_dir(root, task) / "TEST"
    out: Dict[str, List[Path]] = {}
    for path in sorted(folder.glob("results-*.md")) if folder.is_dir() else []:
        env = env_of(path.stem, envs)
        if env:
            out.setdefault(env, []).append(path)
    return out


def tests(root: Path, task: str, data: Dict[str, Any]) -> Dict[str, Any]:
    guide, envs, results = test_results(root, task)
    verdicts = {env: pair[0] for env, pair in results.items()}
    skips = skipped(data, envs, results)  # the user's word: not run, and not a pass
    finished = [bool(guide)] + [verdicts.get(env.upper()) == "PASS" or env.upper() in skips for env in envs]
    finished.append(bool(guide) and all(finished[1:]))
    flags = {index + 1: "failed" for index, env in enumerate(envs) if verdicts.get(env.upper()) == "FAIL"}
    out = steps_of([{"id": "guide"}] + [{"id": "env", "label": env} for env in envs] + [{"id": "done"}], finished, flags)
    for step in out["steps"]:
        if step["id"] == "env" and step["label"].upper() in skips:
            step.update(state="skipped", why=skips[step["label"].upper()])
    out["handoff"] = str((data.get("handoff") or {}).get("env") or "")
    return out


def reviewer(root: Path, task: str, data: Dict[str, Any], number: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """The checks the person asked for (`[review]=n`), one mark each for the version of the work as it is now.
    `number`: an earlier round instead, as it ended: its own checks, and the n of that time (from the history)."""
    from . import taskreview

    review = taskreview.state_of(data)
    if number is not None:
        wanted = taskreview.n_of_round(data, number)
        data = dict(data, round=number, status="closed")  # settled: the checks as they stood, not compared with the files of today
        if not wanted and not taskreview.done_now(data):
            return None
    elif not review["n"] and not any(not item.get("after") and item.get("kind") != taskreview.SELF for item in review["rounds"]):  # checks after the close are not the task's own (1.8.18)
        return None
    info = taskreview.summary(root, task, data, settled=True)
    n = info["n"] if number is None else wanted
    states = ["pass"] * info["passes"]
    total = max(n, len(states))
    if info["pending_round"] and len(states) < total:
        states.append("run")
    elif info["last_verdict"] == "FAIL" and len(states) < total and not info["waived"]:
        states.append("fail")
    states += ["todo"] * (total - len(states))
    return {"n": n, "states": states, "waived": info["waived"], "stamp": n > 0 and info["passes"] >= n}


# The event that ends each step, by kind (the first of the names that the current round has): the time of a step is from the end of the one before it to its own end.
ENDS = {
    "requirement": ("confirm-req", "approve-plan"), "plan": ("approve-plan",), "developing": ("approve-promote", "promote", "handoff"),
    "writeback": ("promote",), "byhand": ("run-record",), "doing": ("close",),
}


def with_timing(found: Dict[str, Any], data: Dict[str, Any]) -> None:
    """Add to each step what the history knows of its time: `s` (seconds, a step that is done and has both ends) or `since` (a step that is now, from when it began). Nothing is guessed:
    a step with an end missing has neither. The test kind has no such events. Time put aside is not part of a step: `since` moves on by it, and a step of a task put aside has `s`, which stands still."""
    from core import copilot_events

    from . import taskinsight  # it needs this module

    steps = found.get("steps") or []
    round_now = int(data.get("round") or 1)
    events = [event for event in data.get("events") or [] if isinstance(event, dict) and int(event.get("round") or 1) == round_now]
    start = None
    if round_now == 1:
        start = copilot_events.seconds(data.get("created_at"))
    else:
        opened = [copilot_events.seconds(event.get("at")) for event in events if event.get("what") == "new-round"]
        start = opened[0] if opened and opened[0] is not None else None
    begin = start
    marks = [(copilot_events.seconds(event.get("at")), str(event.get("what", ""))) for event in data.get("events") or [] if isinstance(event, dict)]
    aside = taskinsight.pauses(sorted(item for item in marks if item[0] is not None))
    now = time.time()
    for step in steps:
        names = ENDS.get(step.get("id", ""), ())
        end = None
        for name in names:
            marks = [copilot_events.seconds(event.get("at")) for event in events if event.get("what") == name]
            marks = [mark for mark in marks if mark is not None]
            if marks:
                end = marks[0] if name != "promote" else marks[-1]
                break
        if step.get("state") == "done" and begin is not None and end is not None and end >= begin:
            step["s"] = round(end - begin - taskinsight.aside(aside, begin, end), 1)
        elif step.get("state") == "now" and begin is not None:
            spent = taskinsight.aside(aside, begin, now)
            if aside and aside[-1][1] == float("inf"):
                step["s"] = round(now - begin - spent, 1)
            else:
                from datetime import datetime, timezone
                step["since"] = datetime.fromtimestamp(begin + spent, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
        begin = end if end is not None else None


def of(root: Path, task: str, data: Optional[Dict[str, Any]] = None, timing: bool = False) -> Optional[Dict[str, Any]]:
    """The ribbon of a task, or None for a kind that has none (a question), a task not started, or one that cannot be read. `timing`: the task page also wants the time of each step."""
    try:
        data = data if data is not None else tasks.read(root, task)
        kind = (data or {}).get("kind", "")
        if not data or kind not in SIMPLE + WRITES_BACK + ("test",):
            return None
        if kind in SIMPLE:
            closed = data.get("status") == "closed"
            found = steps_of([{"id": "doing"}, {"id": "done"}], [closed, closed], {})
        elif kind == "test":
            found = tests(root, task, data)
        else:
            found = write_back(root, task, data)
            mark_ahead(root, task, data, found)
        found.update(kind=kind, round=int(data.get("round") or 1), review=reviewer(root, task, data))
        if timing and kind != "test":
            with_timing(found, data)
        return found
    except Exception:  # noqa: BLE001 - a ribbon is a picture: a task that cannot be read has none
        return None
