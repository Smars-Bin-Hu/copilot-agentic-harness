"""Why a deployment or a run failed, and what changed since it last went well (smars-beta): `ado why`, `ado release-why`, `ado release-diff`.

  ado why <run>                           each failed task of a pipeline run: its errors and its log made short (ado_logview), compared with the same task's log in the last good run of the branch
  ado release-why <release> [--env E]     the same for a classic release, per stage: every attempt in a line, the last failed one in full: the step's number and inputs, its errors, its log
  ado release-diff <release> --env E      the release before it in which this stage succeeded, and what is different: artifact versions and their commits, the stage's steps, the names of variables whose value differs

These commands give facts. They never say what the cause is: that is for the reader, with the evidence. What could not be read is said; it is never shown as "no change".
They only read (GET). A variable's value is never printed.
"""

import json
import re
import types
from pathlib import Path

import ado_defhistory
import ado_defview
import ado_logview

BACK = 50  # releases looked through for the last good one
COMMITS = 30

m = None  # the ado program (bin/ado), set by bind()


def bind(names: dict) -> None:
    global m
    m = types.SimpleNamespace(**names)


def register(add) -> None:
    one = add("release-diff", "what is different from the last release in which a stage succeeded: artifact versions, their commits, the stage's steps, names of variables that differ", "id")
    one.add_argument("--env", required=True, help="the stage (ado release <id> lists them)")
    one.add_argument("--with", dest="other", default="", metavar="RELEASE", help="compare with this release, not with the last good one")


# --- a log ------------------------------------------------------------------------------------------------------------------------------------------------

def keep(folder: str, name: str, text: str) -> tuple:
    """--out: the whole log as a file: (its path, "") or ("", why it was not written: the answer is given all the same). These commands run as reads, so the same places are closed as for the other reads
    (ado_defview.place)."""
    target = str(Path(folder) / name)
    try:
        ado_defview.place(target).write_text(text, encoding="utf-8")
    except (m.Stop, OSError) as error:
        return "", f"  (the whole log was NOT kept: {error})"
    return target, ""


def log_lines(text: str, good: str, about_good: str, whole: str, more: str) -> tuple:
    """(the lines to print, the facts) of one log."""
    seen = ado_logview.view(text, good)
    head = f"  log ({seen['total']} lines, {seen['shown']} shown"
    if seen["compared"]:
        head += f"; + is not in {about_good}; ~ a number stands out" + ("" if seen["new"] or seen["changed"] else ": nothing here differs from it")
    elif about_good:
        head += f"; {about_good}"
    lines = [head + "):", *("  " + line for line in seen["text"].splitlines())]
    if seen["over"]:
        lines.append(f"  {seen['over']} lines were over the limit and are not shown: read them before you say what the cause is")
    lines.append(f"  whole log: {whole}" if whole else f"  (the whole log: {more} --lines A-B, --grep <word> or --tail 0; or add --out <folder>)")
    return lines, {"lines_in_log": seen["total"], "log_view": seen["text"], "not_shown": seen["over"], "compared_with": about_good if seen["compared"] else ""}


def errors_of(task: dict) -> list:
    return [str(entry.get("message") or "") for entry in task.get("issues") or [] if str(entry.get("issueType", entry.get("type", "error"))).lower() == "error"]


def error_text(errors: list) -> list:
    return [f"  error: {ado_logview.short(message)}" for message in errors]


# --- a pipeline run ----------------------------------------------------------------------------------------------------------------------------------------

def good_run(ado, head: dict):
    """The last run of the same pipeline and branch that succeeded before this one, with its task records: (id, records) or (None, why not)."""
    try:
        rows = ado.call("GET", ado.api + "build/builds", {"definitions": (head.get("definition") or {}).get("id"), "$top": 20, "queryOrder": "queueTimeDescending", "maxTime": head.get("queueTime"), "branchName": head.get("sourceBranch"),
                                                          "resultFilter": "succeeded", "api-version": m.API}).get("value") or []
        before = [row for row in rows if row.get("id") and int(row["id"]) < int(head.get("id") or 0)]
        if not before:
            return None, "no run of this branch succeeded before it: nothing to compare with"
        return before[0]["id"], m.timeline(ado, before[0]["id"])
    except m.Stop as error:
        return None, f"the last good run could not be read: {str(error)[:120]}"


def run_why(ado, args) -> str:
    head = ado.call("GET", ado.api + f"build/builds/{args.id}", {"api-version": m.API})
    records = m.timeline(ado, args.id)
    failed = [record for record in records if record.get("result") == "failed" and record.get("type") == "Task"]
    lines, found = [f"run {head.get('id')}  {(head.get('definition') or {}).get('name', '')}  {head.get('result', '')}  commit {str(head.get('sourceVersion', ''))[:8]}  by {m.who(head.get('requestedFor'))}"], []
    if not failed:
        lines.append("no failed task" + ("" if head.get("result") == "failed" else f" (the run is {head.get('result') or head.get('status')})"))
    by_id = {record.get("id"): record for record in records}

    def path_of(record, known):
        names, parent = [str(record.get("name", ""))], known.get(record.get("parentId"))
        while parent:
            names.insert(0, str(parent.get("name", "")))
            parent = known.get(parent.get("parentId"))
        return " > ".join(names)

    def numbered(rows, known):
        """[(path, which of the tasks with this path, record)], in the order they ran."""
        out, count = [], {}
        for record in sorted((row for row in rows if row.get("type") == "Task"), key=lambda row: (str(row.get("parentId") or ""), row.get("order") or 0)):
            where = path_of(record, known)
            count[where] = count.get(where, 0) + 1
            out.append((where, count[where], record))
        return out

    good = good_run(ado, head) if any(record.get("log") for record in failed) else (None, "")
    good_by_path = {}
    if good[0] is not None:
        known = {record.get("id"): record for record in good[1]}
        theirs, ours = numbered(good[1], known), numbered(records, by_id)
        many = lambda rows, where: sum(1 for one in rows if one[0] == where)  # noqa: E731 - used here only
        good_by_path = {record.get("id"): twin for where, number, record in ours for other, at, twin in theirs
                        if (where, number) == (other, at) and many(ours, where) == many(theirs, where) and twin.get("log") and twin.get("result") == "succeeded"}
    for record in failed:
        where = path_of(record, by_id)
        one = {"path": where, "errors": errors_of(record), "log": (record.get("log") or {}).get("id"), "whole_log": ""}
        lines += ["", f"✗ {where}", *error_text(one["errors"])]
        if record.get("log"):
            text = ado.call("GET", ado.api + f"build/builds/{args.id}/logs/{record['log']['id']}", {"api-version": m.API}, text=True)
            if args.out:
                one["whole_log"], not_kept = keep(args.out, f"run-{args.id}-log-{record['log']['id']}.txt", text)
                lines += [not_kept] if not_kept else []
            base, about = "", good[1] if good[0] is None else f"the last good run ({good[0]}) has no log to hold this task against (it ran no such task, skipped it, or ran another number of tasks of this name)"
            if record.get("id") in good_by_path:
                try:
                    base, about = ado.call("GET", ado.api + f"build/builds/{good[0]}/logs/{good_by_path[record.get('id')]['log']['id']}", {"api-version": m.API}, text=True), f"the same task's log in run {good[0]}, the last good one"
                    about += "" if base.strip() else ", which is empty: not compared"
                except m.Stop:
                    about = f"the log of the last good run ({good[0]}) could not be read"
            said, facts = log_lines(text, base, about, one["whole_log"], f"ado log {args.id} {record['log']['id']}")
            lines += said
            one.update(facts)
        found.append(one)
    lines += tail_note(args)
    return json.dumps({"run": head.get("id"), "result": head.get("result"), "failed": found}, indent=2, ensure_ascii=False) if args.json else "\n".join(lines)


# --- a release ---------------------------------------------------------------------------------------------------------------------------------------------

def tasks_of(step: dict) -> list:
    """[(phase, job name, task)] of one deployment attempt, in order."""
    return [(phase, str((job.get("job") or {}).get("name") or phase.get("name") or ""), task) for phase in step.get("releaseDeployPhases") or [] for job in phase.get("deploymentJobs") or [] for task in job.get("tasks") or []]


def result_of(step: dict) -> str:
    return ado_defhistory.outcome(step, [(job, task) for _phase, job, task in tasks_of(step)])


def bad_tasks(step: dict) -> list:
    return [one for one in tasks_of(step) if str(one[2].get("status") or "") in ("failed", "failure", "partiallySucceeded")]


def stage_errors(step: dict) -> list:
    """What Azure DevOps says of an attempt that failed with no failed task: an agent that never came, a gate, a check."""
    said = [str(entry.get("message") or "") for entry in step.get("issues") or []] + [str(phase.get("errorLog") or "") for phase in step.get("releaseDeployPhases") or []]
    return [one for one in said if one.strip()]


def stage_error_text(said: list, pad: str) -> list:
    return [f"{pad}error: {ado_logview.short(one)}" for one in said] or [f"{pad}it failed and no task did, and Azure DevOps gives no message: look at the stage there (an agent, a gate, an approval)"]


def stage_of(found: dict, name: str):
    return next((env for env in found.get("environments") or [] if str(env.get("name", "")).lower() == str(name).lower()), None)


def good_release(ado, found: dict, env: dict) -> tuple:
    """(release, its stage, the attempt that went well) of the last release before this one in which the stage succeeded, or (None, None, why there is none)."""
    here = (found.get("releaseDefinition") or {}).get("id")
    try:
        rows = ado.call("GET", ado.rm + "release/releases", {"definitionId": here, "$top": BACK, "queryOrder": "descending", "$expand": "environments", "maxCreatedTime": found.get("createdOn"), "api-version": m.API}).get("value") or []
        rows = sorted((row for row in rows if int(row.get("id") or 0) < int(found.get("id") or 0)), key=lambda row: -int(row["id"]))
        for row in rows:
            listed = stage_of(row, env.get("name"))
            if not listed or listed.get("status") != "succeeded":
                continue
            whole = ado.call("GET", ado.rm + f"release/releases/{row['id']}", {"api-version": m.API})
            stage = stage_of(whole, env.get("name")) or {}
            went = [step for step in stage.get("deploySteps") or [] if result_of(step) == ado_defhistory.OK]
            if went:
                return whole, stage, went[-1]
        if not rows:
            return None, None, "Azure DevOps names no release of this definition before this one: nothing to compare with"
        return None, None, f"{env.get('name')} succeeded in none of the {len(rows)} releases read before this one: nothing to compare with"
    except m.Stop as error:
        return None, None, f"the releases before this one could not be read: {str(error)[:120]}"


def steps_of(ado, env: dict, groups: dict) -> list:
    """The steps the stage has in this release (its own copy of the definition), as `release-steps` numbers them."""
    return ado_defview.flat(ado_defview.jobs_of(ado, {"deployPhases": env.get("deployPhasesSnapshot") or []}, groups))


def step_named(rows: list, job: str, name: str) -> list:
    """The steps with this name, the ones inside a task group too; those of the job when the job tells them apart."""
    found, stack = [], list(rows)
    while stack:
        row = stack.pop(0)
        if row["name"].lower() == name.lower():
            found.append(row)
        stack = row["inside"] + stack
    return [row for row in found if row["job"].lower() == job.lower()] or found


def attempt_line(number: int, step: dict) -> str:
    result, bad = result_of(step), bad_tasks(step)
    when = m.when(step.get("queuedOn") or next((task.get("startTime") for _p, _j, task in tasks_of(step) if task.get("startTime")), None))
    line = f"  attempt {step.get('attempt') or number}" + (f"  {when}" if when else "") + f": {result}"
    if bad:
        first = (errors_of(bad[0][2]) or [""])[0]
        line += f" at {bad[0][2].get('name')}" + (f": {ado_logview.short(' '.join(first.split()))[:300]}" if first else "")
    return line


def only_there(ado, found: dict, env: dict, step: dict, seen: list, number) -> list:
    """What the log of an earlier failed attempt has that the logs in `seen` (the last failure, the last success) have not: the task's own message is often only an exit code, the same for two causes."""
    phase, _job, task = bad_tasks(step)[0]
    try:
        text = m.release_task_log(ado, found.get("id"), env, phase, task)
    except m.Stop:
        return ["    its log could not be read"]
    if not seen or not seen[0].strip():
        return ["    (the log of the last failed attempt could not be read: the two are not compared; read this one)"]
    known = {ado_logview.kind(ado_logview.clean(line)) for one in seen for line in one.splitlines()}
    here, last = ado_logview.said([ado_logview.clean(line) for line in text.splitlines()]), ado_logview.said([ado_logview.clean(line) for line in seen[0].splitlines()])
    rows, told = [], set()
    for at, line in enumerate(text.splitlines(), 1):
        line = ado_logview.clean(line)
        name = ado_logview.kind(line)
        if name and name not in known and name not in told:
            told.add(name)
            rows.append(f"    {at:>6}+ {ado_logview.short(line)}")
        elif name in last and name not in told and len(here[name][1]) == 1 and len(last[name][1]) == 1 and here[name][1] != last[name][1]:
            told.add(name)
            rows.append(f"    {at:>6}~ {ado_logview.short(line)}   [the log below says: {ado_logview.short(next(iter(last[name][1])))}]")
    more = f"ado release-log {found.get('id')} --env \"{env.get('name')}\" --task \"{task.get('name')}\" --attempt {number}"
    if not rows:
        return ["    its log has no kind of line that the log below has not, and no single number that differs (numbers that vary from line to line were not compared)"]
    return ["    ANOTHER log than the one below; only in this attempt:", *rows[:12], *([f"    ... {len(rows) - 12} more such lines"] if len(rows) > 12 else []), f"    ({more})"]


def tail_note(args) -> list:
    return [] if args.tail is None else ["(--tail does nothing here any more: a log is cut by what is new in it; `ado log` and `ado release-log` take --tail)"]


def release_why(ado, args) -> str:
    found, envs = m.release_env(ado, args.id, args.env)
    lines, facts, groups = [f"release {found.get('id')}  {found.get('name')}  {(found.get('releaseDefinition') or {}).get('name', '')}"], [], {}
    for env in envs:
        steps = env.get("deploySteps") or []
        failed = [step for step in steps if bad_tasks(step)]
        if not failed:
            for number, step in enumerate(steps, 1):  # a deployment that failed before any task ran: an agent that never came, a gate, a check
                if result_of(step) == ado_defhistory.FAILED:
                    said = stage_errors(step)
                    lines += ["", f"✗ {env.get('name')}", attempt_line(number, step), *stage_error_text(said, "  ")]
                    facts.append({"env": env.get("name"), "job": "", "task": "", "errors": said, "whole_log": ""})
            continue
        last = failed[-1]
        lines += ["", f"{env.get('name')}: {env.get('status')}"]
        rows, good, logs = steps_of(ado, env, groups), good_release(ado, found, env), []
        if len(steps) > 1:
            at_attempts = len(lines)
        for phase, job, task in bad_tasks(last):
            name = str(task.get("name") or "")
            one = {"env": env.get("name"), "job": job, "task": name, "attempt": last.get("attempt") or steps.index(last) + 1, "errors": errors_of(task), "step": "", "whole_log": ""}
            lines += ["", f"✗ {env.get('name')} > {job} > {name}" + (f"  (attempt {one['attempt']})" if len(steps) > 1 else "") + ("  (partially succeeded)" if task.get("status") == "partiallySucceeded" else "")]
            match = step_named(rows, job, name)
            if len(match) == 1:
                one["step"] = "#" + match[0]["n"]
                lines += ["  the step, as this release has it:", *ado_defview.step_line({**match[0], "inside": []}, "    ", True)]
            elif rows:
                lines.append(f"  (which step of the definition this is: {'several have this name: ' + ', '.join('#' + row['n'] for row in match) if match else 'no step has this name; ado release-steps lists them'})")
            lines += error_text(one["errors"])
            try:
                text = m.release_task_log(ado, found.get("id"), env, phase, task)
            except m.Stop as error:
                text = ""
                lines.append(f"  (no log: {str(error)[:200]})")
            if text:
                if args.out:
                    one["whole_log"], not_kept = keep(args.out, f"release-{found.get('id')}-{re.sub(r'[^A-Za-z0-9_.-]+', '_', str(env.get('name')))}-task-{task.get('id')}.txt", text)
                    lines += [not_kept] if not_kept else []
                base, about = "", good[2] if good[0] is None else f"release {good[0].get('id')}, the last in which {env.get('name')} succeeded, has no task of this name in a job of this name that succeeded: not compared"
                if good[0] is not None:
                    like = lambda step: [part for part in tasks_of(step) if part[2].get("name") == name and part[1] == job]  # noqa: E731 - used twice, here
                    ours, theirs = like(last), like(good[2])
                    twin = [theirs[at] for at, part in enumerate(ours) if part[2] is task and len(ours) == len(theirs) and theirs[at][2].get("status") in ado_defhistory.DONE]
                    if len(theirs) and len(ours) != len(theirs):
                        about = f"the job has {len(ours)} steps of this name, release {good[0].get('id')} had {len(theirs)}: not compared"
                    if twin:
                        try:
                            base, about = m.release_task_log(ado, good[0].get("id"), good[1], twin[0][0], twin[0][2]), f"the same step's log in release {good[0].get('id')}, the last in which {env.get('name')} succeeded"
                            about += "" if base.strip() else ", which is empty: not compared"
                        except m.Stop:
                            about = f"the log of release {good[0].get('id')}, the last in which {env.get('name')} succeeded, could not be read"
                logs += [text, base]
                said, more = log_lines(text, base, about, one["whole_log"], f"ado release-log {found.get('id')} --env \"{env.get('name')}\" --task \"{name}\"" + (f" --attempt {one['attempt']}" if len(steps) > 1 else ""))
                lines += said
                one.update(more)
            facts.append(one)
        if len(steps) > 1:  # the other attempts, once the logs to hold theirs against are read
            told = []
            for number, step in enumerate(steps, 1):
                told.append(attempt_line(number, step))
                if step is not last and bad_tasks(step):
                    told += only_there(ado, found, env, step, logs, step.get("attempt") or number)
                elif result_of(step) == ado_defhistory.FAILED and not bad_tasks(step):
                    told += stage_error_text(stage_errors(step), "    ")
                    facts.append({"env": env.get("name"), "job": "", "task": "", "attempt": step.get("attempt") or number, "errors": stage_errors(step), "whole_log": ""})
            if steps[-1] is not last:
                told.append("  (the last attempt FAILED before a task did, see above; below is the last attempt with a failed task)" if result_of(steps[-1]) == ado_defhistory.FAILED else f"  (the last attempt: {result_of(steps[-1])}; below is the last one that failed)")
            lines[at_attempts:at_attempts] = told
        lines += ["", f"what changed since it last went well: ado release-diff {found.get('id')} --env \"{env.get('name')}\""]
    if not facts:
        lines.append("no failed task (" + ", ".join(f"{env.get('name')}:{env.get('status')}" for env in envs) + ")")
    lines += tail_note(args)
    return json.dumps({"release": found.get("id"), "failed": facts}, indent=2, ensure_ascii=False) if args.json else "\n".join(lines)


# --- what changed -------------------------------------------------------------------------------------------------------------------------------------------

def version_of(artifact: dict) -> tuple:
    ref = artifact.get("definitionReference") or {}
    version = ref.get("version") or {}
    branch = (ref.get("branch") or ref.get("branches") or {}).get("name") or ""
    return str(version.get("id") or ""), str(version.get("name") or version.get("id") or "?"), str(branch).replace("refs/heads/", "")


def commits_between(ado, artifact: dict, old: str, new: str) -> list:
    """The commits from one build to another, as lines."""
    project = ((artifact.get("definitionReference") or {}).get("project") or {}).get("id")
    api = f"{ado.org_url}/{project}/_apis/" if project else ado.api
    back = int(new) < int(old)
    low, high = (new, old) if back else (old, new)
    try:
        answer = ado.call("GET", api + "build/changes", {"fromBuildId": low, "toBuildId": high, "$top": COMMITS + 1, "api-version": m.API})
    except m.Stop as error:
        return [f"      the commits could not be read: {str(error)[:160]} (this does not mean there are none)"]
    rows = answer if isinstance(answer, list) else answer.get("value") or []
    lines = ["      an OLDER build than the good one: these commits are missing here"] if back else []
    lines += [f"      {str(row.get('id', ''))[:8]}  {m.when(row.get('timestamp'))}  {m.who(row.get('author'))}  {' '.join(str(row.get('message') or '').split())[:160]}" for row in rows[:COMMITS]]
    if len(rows) > COMMITS:
        lines.append(f"      ... more than {COMMITS}: `ado changes <build>` per build, or git log between the two commits")
    return lines if rows else lines + ["      Azure DevOps names no commit between the two builds"]


def artifacts_text(ado, old: dict, new: dict) -> list:
    was, now = ({str(one.get("alias")): one for one in found.get("artifacts") or []} for found in (old, new))
    lines = [f"    {alias}: not in this release" for alias in was if alias not in now]
    for alias, artifact in now.items():
        if alias not in was:
            lines.append(f"    {alias}: new, {version_of(artifact)[1]}")
            continue
        (a, a_name, a_branch), (b, b_name, b_branch) = version_of(was[alias]), version_of(artifact)
        if "?" in (a_name, b_name):
            lines.append(f"    {alias}: Azure DevOps gives no version for it here: not compared")
            continue
        sources = [str(((one.get("definitionReference") or {}).get("definition") or {}).get("id") or "") for one in (was[alias], artifact)]
        if sources[0] != sources[1]:
            lines.append(f"    {alias}: from ANOTHER source: {((was[alias].get('definitionReference') or {}).get('definition') or {}).get('name') or sources[0]} {a_name} -> {((artifact.get('definitionReference') or {}).get('definition') or {}).get('name') or sources[1]} {b_name}")
            continue
        if a == b if a and b else a_name == b_name:
            lines.append(f"    {alias}: the same ({b_name})")
            continue
        lines.append(f"    {alias}: {a_name} -> {b_name}" + (f"   branch {a_branch or '?'} -> {b_branch or '?'}" if a_branch != b_branch else ""))
        if str(artifact.get("type") or "").lower() == "build" and a.isdigit() and b.isdigit():
            lines += commits_between(ado, artifact, a, b)
        else:
            lines.append(f"      a {artifact.get('type') or '?'} artifact: its commits are not read here (in the repository: git log {a[:12]}..{b[:12]})")
    return lines or ["    neither release names an artifact"]


def inputs_text(old: dict, new: dict, pad: str = "      ") -> list:
    """The inputs of a step that differ, both values."""
    cut = lambda key, value: ado_logview.short(" ".join(str(ado_defview.shown(key, value)).split())) if value not in (None, "") else "(empty)"  # noqa: E731 - one use
    return [f"{pad}{key}: {cut(key, old['inputs'].get(key))}\n{pad}{' ' * len(key)}  -> {cut(key, new['inputs'].get(key))}" for key in sorted(set(old["inputs"]) | set(new["inputs"])) if old["inputs"].get(key) != new["inputs"].get(key)]


TOLD = {"workflowTasks", "inputs", "name", "displayName", "enabled", "condition", "continueOnError", "taskId", "version", "task", "definitionType", "refName", "rank"}  # compared as steps, or only a name for a machine


def leaves(node, path: str = "") -> dict:
    """{path: value} of what a nested setting holds."""
    if isinstance(node, dict):
        return {key: value for name, one in node.items() for key, value in leaves(one, f"{path}.{name}" if path else str(name)).items()}
    if isinstance(node, list):
        return {path: json.dumps(node, sort_keys=True, default=str)} if node else {}
    return {} if node in (None, "", False, 0) else {path: node}


def settings_text(old: dict, new: dict) -> list:
    """The settings of a job (agent pool, demands, timeouts) and of a step beside its inputs that differ. A step's own environment variables: the names only."""
    lines = []

    def tell(where: str, a: dict, b: dict) -> None:
        was, now = ({key: value for key, value in leaves({name: one for name, one in side.items() if name not in TOLD}).items()} for side in (a, b))
        for key in sorted(set(was) | set(now)):
            if was.get(key) != now.get(key):
                lines.append(f"~ {where}: {key}: " + ("another value" if key.startswith("environment.") else f"{ado_logview.short(str(ado_defview.shown(key, was.get(key, '(not set)'))))} -> {ado_logview.short(str(ado_defview.shown(key, now.get(key, '(not set)'))))}"))

    was, now = old.get("deployPhasesSnapshot") or [], new.get("deployPhasesSnapshot") or []
    for at, phase in enumerate(now):
        twin = next((one for one in was if one.get("name") == phase.get("name")), was[at] if at < len(was) else None)
        if twin is None:
            continue
        tell(f"job {phase.get('name') or at + 1}", twin, phase)
        count: dict = {}
        for number, task in enumerate(phase.get("workflowTasks") or [], 1):
            name = str(task.get("name") or task.get("displayName") or "")
            count[name] = count.get(name, 0) + 1
            same = [one for one in twin.get("workflowTasks") or [] if str(one.get("name") or one.get("displayName") or "") == name]
            if len(same) >= count[name]:
                tell(f"#{number} {name}", same[count[name] - 1], task)
    return lines


def steps_text(ado, old: dict, new: dict) -> list:
    if not old.get("deployPhasesSnapshot") or not new.get("deployPhasesSnapshot"):
        return ["    Azure DevOps gave no steps for " + ("the good release" if not old.get("deployPhasesSnapshot") else "this release") + ": not compared"]
    groups: dict = {}
    was, now = steps_of(ado, old, groups), steps_of(ado, new, groups)
    lines = []
    for line in ado_defview.differences(was, now, len({row["job"] for row in was + now}) > 1):
        lines.append("    " + line)
        if line.startswith("~"):
            here = next((row for row in now if ado_defview.label(row, len({one["job"] for one in was + now}) > 1) == line[2:].split(": ", 1)[0] or line[2:].startswith(ado_defview.label(row, len({one["job"] for one in was + now}) > 1) + ":")), None)
            twins = [row for row in was if here and ado_defview.same_key(row) == ado_defview.same_key(here)]
            if here and len(twins) == 1:
                lines += inputs_text(twins[0], here)
    lines += ["    " + line for line in settings_text(old, new)]
    if groups:
        lines.append("    (the steps inside a task group are read as they are today: a change there does not show. Task groups: " + ", ".join(str(group.get("name") or key) + f" revision {group.get('revision')}" + (f", changed {m.when(group.get('modifiedOn'))}" if group.get("modifiedOn") else "") if group else str(key) for key, group in groups.items()) + ")")
    return lines if any(not line.startswith("    (") for line in lines) else ["    the same steps, with the same inputs and settings", *lines]


def variables_text(old: dict, new: dict) -> list:
    """Names only; a secret's value is never given by Azure DevOps, so whether it changed cannot be told."""
    was, now, lines = old or {}, new or {}, []
    for name in sorted(set(was) | set(now), key=str.lower):
        if name not in was or name not in now:
            lines.append(f"{name}: " + ("new" if name not in was else "gone"))
        elif (was[name] or {}).get("isSecret") or (now[name] or {}).get("isSecret"):
            lines.append(f"{name}: a secret, cannot be compared")
        elif ((was[name] or {}).get("value") or "") != ((now[name] or {}).get("value") or ""):
            lines.append(f"{name}: another value")
    return lines


def group_ids(value) -> set:
    return {str(one.get("id") if isinstance(one, dict) else one) for one in value or []}


def release_diff(ado, args) -> str:
    found, envs = m.release_env(ado, args.id, args.env)
    env = envs[0]
    if args.other:
        other = ado.call("GET", ado.rm + f"release/releases/{args.other}", {"api-version": m.API})
        stage = stage_of(other, args.env)
        if not stage:
            raise m.Stop(f"release {args.other} has no stage {args.env}")
        if (other.get("releaseDefinition") or {}).get("id") != (found.get("releaseDefinition") or {}).get("id"):
            raise m.Stop(f"release {args.other} is of another release definition ({(other.get('releaseDefinition') or {}).get('name')})")
    else:
        other, stage, why = good_release(ado, found, env)
        if other is None:
            raise m.Stop(f"{why}. Name a release to compare with: --with <release>")
    lines = [f"{env.get('name')} of release {found.get('id')} ({env.get('status')}) against release {other.get('id')} ({stage.get('status')}, {m.when(other.get('createdOn'))})" + ("" if args.other else ", the last in which it succeeded")]
    lines += ["  artifacts", *artifacts_text(ado, other, found), "  steps of the stage", *steps_text(ado, stage, env), "  variables (names only)"]
    told = [f"    {line}" for line in variables_text(other.get("variables"), found.get("variables"))] + [f"    {env.get('name')}: {line}" for line in variables_text(stage.get("variables"), env.get("variables"))]
    lines += told or ["    the same"]
    groups = (group_ids(other.get("variableGroups")) | group_ids(stage.get("variableGroups")), group_ids(found.get("variableGroups")) | group_ids(env.get("variableGroups")))
    if groups[0] != groups[1]:
        lines.append(f"    variable groups: {', '.join(sorted(groups[0])) or 'none'} -> {', '.join(sorted(groups[1])) or 'none'}")
    elif groups[1]:
        lines.append(f"    the same variable groups ({', '.join(sorted(groups[1]))}); a value changed inside one does not show here: `ado vargroup <name>`")
    lines.append("not compared: the data, the servers, permissions, anything outside Azure DevOps")
    return json.dumps({"release": found.get("id"), "with": other.get("id"), "env": env.get("name"), "lines": lines}, indent=2, ensure_ascii=False) if args.json else "\n".join(lines)


def lines_of(text: str, span: str, what: str) -> str:
    """--lines A-B of a log, numbered as `why` and `release-why` number them (a long line whole)."""
    every = text.splitlines()
    match = re.match(r"^(\d+)(?:-(\d+))?$", span.strip())
    first, last = (int(match.group(1)), int(match.group(2) or match.group(1))) if match else (0, 0)
    if not match or first < 1 or last < first:
        raise m.Stop(f"--lines {span}: two line numbers, such as 120-180")
    if first > len(every):
        raise m.Stop(f"--lines {span}: {what} has {len(every)} lines")
    last = min(last, len(every), first + 499)
    return "\n".join(f"{at:>6}  {ado_logview.clean(every[at - 1])}" for at in range(first, last + 1)) + f"\n(lines {first}-{last} of {len(every)})"
