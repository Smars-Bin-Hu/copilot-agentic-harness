"""What really happened in the last releases of a classic release definition (smars-beta): `ado release-history`.

A knowledge card about a pipeline needs, per step, what its failures look like and how long it takes. This command reads the last N releases of a definition (the list,
then each release's detail) and counts, from what ran:

  ado release-history <definition>                  one line per stage: attempts read, succeeded / failed / cancelled / not deployed, the median time of a successful
                                                    deployment, the steps that failed most
  ado release-history <definition> --stage NAME     one line per step (the order and #N numbers of the stage's latest deployment, per job): runs, failed, skipped,
                                                    median time of the runs that succeeded; under a step that failed: its distinct failure messages, how often, the
                                                    latest release, and how often a later attempt of the same stage in the same release got the step through
  --top N                                           how many releases (default 20, at most 50)
  --out FILE                                        writes what would be printed into FILE and prints one line

It only reads (GET). It never prints a variable's value. A message is the first issue of the failed task, on one line, cut at 200 characters.

This file lives in `lib/`, not in `bin/`. `bin/ado` loads it and hands itself over (`bind`).
"""

import json
import statistics
import types
from datetime import datetime
from pathlib import Path

import ado_defview  # --out is written the same way

MAX_TOP = 50
CUT = 200  # characters of a failure message
OK, FAILED, CANCELLED, NOT_DEPLOYED = "succeeded", "failed", "cancelled", "not deployed"
DONE = ("succeeded", "success", "partiallySucceeded")
BAD = ("failed", "failure")

m = None  # the ado program (bin/ado), set by bind()


def bind(names: dict) -> None:
    """`names` are the globals of bin/ado (Stop, API, release_definition, ...), read once it has loaded them all."""
    global m
    m = types.SimpleNamespace(**names)


def register(add) -> None:
    one = add("release-history", "what the last releases of a definition did: per stage the outcomes and time, per step (--stage) how often and how it failed", "definition")
    one.add_argument("--top", type=int, default=20, help="how many releases to read (default 20, at most 50)")
    one.add_argument("--stage", default=None, help="the steps of this stage (its name, any case)")
    one.add_argument("--out", default=None, metavar="FILE", help="write the answer into this file and print one line")


# --- reading ----------------------------------------------------------------------------------------------------------------------------------------------

def stamp(text):
    try:
        return datetime.fromisoformat(str(text)[:19])
    except (ValueError, TypeError):
        return None


def span(start, finish):
    a, b = stamp(start), stamp(finish)
    return (b - a).total_seconds() if a and b and b >= a else None


def clock(total: float) -> str:
    total = int(round(total))
    return f"{total // 60}m{total % 60:02d}s"


def middle(values: list) -> str:
    return clock(statistics.median(values)) if values else "-"


def one_line(text: str) -> str:
    return " ".join(str(text).split())[:CUT]


def message_of(task: dict) -> str:
    issues = task.get("issues") or []
    errors = [entry for entry in issues if str(entry.get("issueType", entry.get("type", "error"))).lower() == "error"]
    first = (errors or issues or [{}])[0].get("message") or ""
    return one_line(first) or "(no message)"


def attempt_tasks(step: dict) -> list:
    """[(job name, task)] of one deployment attempt, in order."""
    out = []
    for phase in step.get("releaseDeployPhases") or []:
        for job in phase.get("deploymentJobs") or []:
            name = str((job.get("job") or {}).get("name") or phase.get("name") or "")
            out += [(name, task) for task in job.get("tasks") or []]
    return out


def outcome(step: dict, tasks: list) -> str:
    status = str(step.get("status") or "")
    if status in DONE:
        return OK
    if status in BAD or status == "rejected":
        return FAILED
    if status in ("canceled", "cancelled"):
        return CANCELLED
    if status in ("notDeployed", "notStarted", "queued"):
        return NOT_DEPLOYED
    states = [str(task.get("status") or "") for _job, task in tasks]
    if any(one in BAD for one in states):
        return FAILED
    if any(one in ("canceled", "cancelled") for one in states):
        return CANCELLED
    if states and all(one in DONE or one == "skipped" for one in states):
        return OK
    return NOT_DEPLOYED


def deployment_seconds(tasks: list):
    starts = [stamp(task.get("startTime")) for _job, task in tasks if stamp(task.get("startTime"))]
    ends = [stamp(task.get("finishTime")) for _job, task in tasks if stamp(task.get("finishTime"))]
    return (max(ends) - min(starts)).total_seconds() if starts and ends and max(ends) >= min(starts) else None


def read_releases(ado, definition: str, top: int) -> list:
    """[release detail], newest first; each with its date."""
    rows = ado.call("GET", ado.rm + "release/releases", {"definitionId": definition, "$top": top, "queryOrder": "descending", "api-version": m.API}).get("value") or []
    return [ado.call("GET", ado.rm + f"release/releases/{row.get('id')}", {"api-version": m.API}) for row in rows]


def attempts_of(releases: list) -> list:
    """One record per stage per release: {stage, release, date, attempts: [{outcome, tasks, seconds}]} (no attempts: not deployed)."""
    out = []
    for found in releases:
        for env in found.get("environments") or []:
            attempts = []
            for step in env.get("deploySteps") or []:
                tasks = attempt_tasks(step)
                attempts.append({"outcome": outcome(step, tasks), "tasks": tasks, "seconds": deployment_seconds(tasks)})
            out.append({"stage": str(env.get("name")), "release": str(found.get("name") or found.get("id")), "id": found.get("id") or 0, "date": str(found.get("createdOn") or "")[:10], "attempts": attempts})
    return out


def failing_names(records: list) -> dict:
    count: dict = {}
    for record in records:
        for one in record["attempts"]:
            for _job, task in one["tasks"]:
                if str(task.get("status") or "") in BAD:
                    count[str(task.get("name"))] = count.get(str(task.get("name")), 0) + 1
    return count


def overview(head: str, records: list, stages: list) -> tuple:
    lines, facts = [head], []
    for stage in stages:
        mine = [record for record in records if record["stage"] == stage]
        done = {OK: 0, FAILED: 0, CANCELLED: 0, NOT_DEPLOYED: 0}
        times = []
        for record in mine:
            if not record["attempts"]:
                done[NOT_DEPLOYED] += 1
            for one in record["attempts"]:
                done[one["outcome"]] += 1
                if one["outcome"] == OK and one["seconds"] is not None:
                    times.append(one["seconds"])
        failing = sorted(failing_names(mine).items(), key=lambda pair: (-pair[1], pair[0]))[:3]
        total = sum(done.values())
        text = f"{stage}  {total} attempts: {done[OK]} succeeded, {done[FAILED]} failed, {done[CANCELLED]} cancelled, {done[NOT_DEPLOYED]} not deployed  median {middle(times)}"
        text += "  failed most: " + ", ".join(f"{name} x{n}" for name, n in failing) if failing else ""
        lines.append(text)
        facts.append({"stage": stage, "attempts": total, "succeeded": done[OK], "failed": done[FAILED], "cancelled": done[CANCELLED], "not_deployed": done[NOT_DEPLOYED],
                      "median_seconds": statistics.median(times) if times else None, "failed_most": [{"step": name, "count": n} for name, n in failing]})
    return "\n".join(lines), facts


def key_of(job: str, task: dict) -> tuple:
    return (job.lower(), str(task.get("name") or "?").lower())


def stage_view(head: str, records: list, stage: str, now: dict = None) -> tuple:
    """`now`: step name -> its number in the definition today (as `release-steps` and `step-set` count it, the steps turned off included); a step not in it is shown without a number."""
    mine = sorted([record for record in records if record["stage"] == stage], key=lambda record: -(record["id"] or 0))  # newest first
    latest = next((record for record in mine if any(one["tasks"] for one in record["attempts"])), None)
    if latest is None:
        raise m.Stop(f"stage {stage} was not deployed in the {len({record['release'] for record in records})} releases read")
    newest = [one for one in latest["attempts"] if one["tasks"]][-1]
    order, numbered, counters = [], {}, {}
    for job, task in newest["tasks"]:
        counters[job] = counters.get(job, 0) + 1
        key = key_of(job, task)
        if key not in numbered:
            numbered[key] = f"#{counters[job]}" if now is None else f"#{now[str(task.get('name'))]}" if str(task.get("name")) in now else "-"
            order.append((job, str(task.get("name") or "?"), key))
    stats: dict = {}

    def slot(job: str, task: dict) -> dict:
        return stats.setdefault(key_of(job, task), {"job": job, "name": str(task.get("name") or "?"), "runs": 0, "failed": 0, "skipped": 0, "times": [], "fails": {}})

    for record in mine:
        for at, one in enumerate(record["attempts"]):
            for job, task in one["tasks"]:
                status, item = str(task.get("status") or ""), slot(job, task)
                if status == "skipped":
                    item["skipped"] += 1
                    continue
                if status in ("pending", "notStarted", ""):
                    continue
                item["runs"] += 1
                if status in DONE:
                    seconds = span(task.get("startTime"), task.get("finishTime"))
                    if seconds is not None:
                        item["times"].append(seconds)
                elif status in BAD:
                    item["failed"] += 1
                    found = item["fails"].setdefault(message_of(task), {"count": 0, "last": record, "later": 0, "got_through": 0})
                    found["count"] += 1
                    if (record["id"] or 0) > (found["last"]["id"] or 0):
                        found["last"] = record
                    later = [other for other in record["attempts"][at + 1:] if any(key_of(j, t) == key_of(job, task) for j, t in other["tasks"])]
                    if later:
                        found["later"] += 1
                        if any(str(t.get("status") or "") in DONE and key_of(j, t) == key_of(job, task) for j, t in later[0]["tasks"]):
                            found["got_through"] += 1

    def lines_of(item: dict, label: str, pad: str) -> list:
        out = [f"{pad}{label}  runs {item['runs']}  failed {item['failed']}  skipped {item['skipped']}  median {middle(item['times'])}"]
        for message, found in sorted(item["fails"].items(), key=lambda pair: (-pair[1]["count"], pair[0]))[:3]:
            out.append(f"{pad}    {message}  x{found['count']}  last {found['last']['release']}, {found['last']['date']}")
            if found["got_through"]:
                out.append(f"{pad}    then: rerun succeeded {found['got_through']} of {found['later']} times")
        return out

    lines, rows = [head, f"stage {stage}"], []
    many = len({job for job, _name, _key in order}) > 1
    shown_job = None
    for job, name, key in order:
        if many and job != shown_job:
            lines.append(job)
            shown_job = job
        item = stats[key]
        lines += lines_of(item, f"{numbered[key]} {name}" if numbered[key] != "-" else f"{name}  (not a step of the definition now)", "  " if many else "")
        rows.append({"job": job, "n": numbered[key], "step": name, "runs": item["runs"], "failed": item["failed"], "skipped": item["skipped"],
                     "median_seconds": statistics.median(item["times"]) if item["times"] else None,
                     "failures": [{"message": text, "count": found["count"], "last_release": found["last"]["release"], "last_date": found["last"]["date"], "rerun_got_through": found["got_through"], "rerun_of": found["later"]}
                                  for text, found in sorted(item["fails"].items(), key=lambda pair: (-pair[1]["count"], pair[0]))[:3]]})
    old = [item for key, item in stats.items() if key not in numbered]
    if old:
        lines.append("only in older releases")
        for item in old:
            lines += lines_of(item, f"{item['job'] + ' ' if many else ''}{item['name']}", "  ")
    if now is not None:
        lines.append("#N is the step's number in the definition as it is now: `ado release-steps` and `ado step-set` count the same way.")
    return "\n".join(lines), rows


def numbers_now(ado, definition, stage: str):
    """Step name -> `N` in the definition as it is now, for the names that one step of the stage has; None when the definition or the stage cannot be read (the steps are then counted as they ran)."""
    try:
        found = ado.call("GET", ado.rm + f"release/definitions/{definition}", {"api-version": m.API})
    except m.Stop:
        return None  # the history still stands; its steps are then counted as they ran
    env = next((one for one in found.get("environments") or [] if isinstance(one, dict) and str(one.get("name", "")).lower() == stage.lower()), None)
    if env is None:
        return None  # the stage is gone from the definition: its steps are counted as they ran
    rows = [row for _job, steps in ado_defview.jobs_of(ado, env, {}) for row in steps]
    names = [row["name"] for row in rows]
    return {row["name"]: row["n"] for row in rows if names.count(row["name"]) == 1}


def release_history(ado, args) -> str:
    if not 1 <= args.top <= MAX_TOP:
        raise m.Stop(f"--top {args.top}: between 1 and {MAX_TOP} releases")
    definition = m.release_definition(ado, args.definition)
    releases = read_releases(ado, definition, args.top)
    if not releases:
        raise m.Stop(f"release definition {args.definition} has no releases yet")
    name = str((releases[0].get("releaseDefinition") or {}).get("name") or args.definition)
    dates = sorted(str(found.get("createdOn") or "")[:10] for found in releases)
    head = f"release definition {definition}  {name}: read {len(releases)} releases, {dates[0]} to {dates[-1]}"
    records = attempts_of(releases)
    stages: list = []
    for record in records:
        if record["stage"] not in stages:
            stages.append(record["stage"])
    if args.stage:
        stage = next((one for one in stages if one.lower() == args.stage.lower()), None)
        if stage is None:
            raise m.Stop(f"none of the {len(releases)} releases read has the stage {args.stage}; they have: {', '.join(stages) or 'none'}. The definition may have it (a stage added later): `ado release-steps {definition}`")
        text, facts = stage_view(head, records, stage, numbers_now(ado, definition, stage))
    else:
        text, facts = overview(head, records, stages)
    if args.json:
        text = json.dumps({"definition": definition, "name": name, "releases": len(releases), "from": dates[0], "to": dates[-1], **({"stage": stage, "steps": facts} if args.stage else {"stages": facts})}, indent=2, ensure_ascii=False)
    if args.out:
        return ado_defview.write_out(args.out, text)
    return text
