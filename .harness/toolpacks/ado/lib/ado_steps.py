"""The steps of a classic release, changed (smars-beta): `ado step-add` puts in one step, `ado step-set` changes one (its inputs, its name, on or off).

What is changed is one of three things, named with one option:
  --def <definition>   a release definition: every release created after it runs the new steps; releases already created keep theirs
  --release <id>       one release: only its stages that have not been deployed (Releases - Update Release, the stage's deployPhasesSnapshot)
  --taskgroup <name>   a task group: every pipeline that uses it runs the new steps (the output lists the release definitions that use it)

The whole thing is read, one step is put in or changed in memory, and the whole is written back. A definition and a task group go back with the revision they were read with,
so a change made by someone else in between is refused by Azure DevOps; a release has no revision: the last write wins, as with `release-set`. `--check` (written last) reads and says what would change, and writes nothing: the gate lets it run as a read.
There is no delete: a step is turned off (`step-set --disable`).

This file lives in `lib/`, not in `bin/`: every file of `bin/` is a program on the agent's PATH. `bin/ado` loads it and hands itself over (`bind`), so the connection,
the calls and `Stop` are the program's own.
"""

import copy
import re
import sys
import types

TASK_GROUPS = "7.1"  # Taskgroups - Update documents api-version=7.1 (as `release-def` reads them)
EDITABLE = ("notStarted", "scheduled", "undefined")  # the stages of a release whose steps may change: nothing has run there yet
DEPLOYING = ("inProgress", "queued")

m = None  # the ado program (bin/ado), set by bind()


def bind(names: dict) -> None:
    """`names` are the globals of bin/ado (Stop, API, pairs, release_definition, ...), read once it has loaded them all."""
    global m
    m = types.SimpleNamespace(**names)


# --- the command line -------------------------------------------------------------------------------------------------------------------------------------

def register(add) -> None:
    """Adds step-add and step-set to the parser of bin/ado; `add(name, text)` is its own helper (it adds --json, --conn, --org, --project)."""
    one = add("step-add", "put one step into a job of a release definition (--def), of one release's stage not deployed yet (--release) or of a task group (--taskgroup): a copy of a step there (--like) or a task by name (--task); held for the person's approval; --check (last) only says what would change")
    targets(one)
    place = one.add_mutually_exclusive_group(required=True)
    place.add_argument("--after", metavar="STEP", help="after this step (its name, or #N: the Nth step of the job)")
    place.add_argument("--before", metavar="STEP", help="before this step")
    place.add_argument("--first", action="store_true", help="as the first step of the job")
    place.add_argument("--last", action="store_true", help="as the last step of the job")
    what = one.add_mutually_exclusive_group(required=True)
    what.add_argument("--like", metavar="STEP", help="a copy of this step (with its task, version and inputs), changed with --input: the way to add one more step like the ones there")
    what.add_argument("--task", metavar="NAME", help="a task by its name, NAME or NAME@MAJOR (PowerShell@2, PythonScript@0); without @ the newest major version")
    one.add_argument("--name", default=None, help="the new step's name (needed with --like)")
    one.add_argument("--input", action="append", default=[], metavar="K=V", help="an input of the new step, more than once; only an input the step has")
    one.add_argument("--disabled", action="store_true", help="put it in turned off")
    one.add_argument("--check", action="store_true", help="read and say what would change; write nothing")

    one = add("step-set", "change one step of a job of a release definition (--def), of one release's stage not deployed yet (--release) or of a task group (--taskgroup): its inputs, its name, turn it on or off; held for the person's approval; --check (last) only says what would change")
    targets(one)
    one.add_argument("--step", required=True, help="the step: its name, or #N (the Nth step of the job)")
    one.add_argument("--input", action="append", default=[], metavar="K=V", help="a new value of an input the step has, more than once")
    one.add_argument("--name", default=None, help="a new name")
    switch = one.add_mutually_exclusive_group()
    switch.add_argument("--enable", action="store_true", help="turn it on")
    switch.add_argument("--disable", action="store_true", help="turn it off (there is no delete)")
    one.add_argument("--check", action="store_true", help="read and say what would change; write nothing")


def targets(one) -> None:
    target = one.add_mutually_exclusive_group(required=True)
    target.add_argument("--def", dest="definition", metavar="DEFINITION", help="a release definition, by id or name: every release created after this")
    target.add_argument("--release", metavar="ID", help="one release, by id: only its stages not deployed yet")
    target.add_argument("--taskgroup", metavar="NAME", help="a task group, by name or id: every pipeline that uses it")
    one.add_argument("--stage", default="", help="the stage (not with --taskgroup)")
    one.add_argument("--job", default="", help="the job of the stage, when it has more than one")


# --- what is changed --------------------------------------------------------------------------------------------------------------------------------------

def name_of(step: dict) -> str:
    return str(step.get("name") or step.get("displayName") or "?")


def group_id_of(step: dict) -> str:
    """The task group a step of a job stands for, or ""."""
    ref = step.get("task") or {}
    if (step.get("definitionType") or ref.get("definitionType")) == "metaTask":
        return str(step.get("taskId") or ref.get("id") or "")
    return ""


def task_groups(ado) -> list:
    return ado.call("GET", ado.api + "distributedtask/taskgroups", {"api-version": TASK_GROUPS}).get("value") or []


def task_group(ado, text: str) -> dict:
    rows = task_groups(ado)
    found = [row for row in rows if str(row.get("id")) == text] or [row for row in rows if str(row.get("name", "")).lower() == text.lower()]
    if len(found) == 1:
        return found[0]
    near = [row for row in rows if text.lower() in str(row.get("name", "")).lower()]
    raise m.Stop(f"no task group {text}" + (f"; task groups named like it: {', '.join(str(row.get('name')) for row in near[:20])}" if near else f"; the task groups: {', '.join(str(row.get('name')) for row in rows[:40]) or 'none'}"))


def group_of(ado, group_id: str, cache: dict) -> dict:
    if group_id not in cache:
        try:
            found = ado.call("GET", ado.api + f"distributedtask/taskgroups/{group_id}", {"api-version": TASK_GROUPS}).get("value") or []
            cache[group_id] = found[0] if found else {}
        except m.Stop:
            cache[group_id] = {}
    return cache[group_id]


def no_hidden_check(args) -> None:
    """The gate lets a line that ends in `--check` run as a read, and it reads the line without its quotes. A value that ends in the word `--check` (`--input 'script=echo --check'`)
    would pass as a read and still write: refused here, so that only a real `--check` passes the gate unasked."""
    if not args.check and any(re.search(r"(?<!\S)--check(?!\S)", word) for word in sys.argv[1:]):
        raise m.Stop("the word --check stands inside a value: write --check alone, last, to only see what would change; or change the value so that it does not hold --check")


def load(ado, args) -> dict:
    """`{kind, label, body, stages, put}`: what the step lives in, read whole. `stages` is [(stage, its jobs)] (none for a task group); `put` writes `body` back."""
    no_hidden_check(args)
    if args.taskgroup:
        if args.stage or args.job:
            raise m.Stop("a task group has no stages or jobs: leave out --stage and --job")
        found = task_group(ado, args.taskgroup)
        body = group_of(ado, str(found.get("id")), {}) or found  # the one task group, whole, as it is written back
        return {"kind": "taskgroup", "label": f"task group {body.get('name')}", "body": body, "stages": [],
                "put": lambda: ado.call("PUT", ado.api + f"distributedtask/taskgroups/{body.get('id')}", {"api-version": TASK_GROUPS}, body)}
    if args.release:
        if not re.fullmatch(r"\d+", str(args.release)):
            raise m.Stop(f"--release takes a release's id, a number; {args.release!r} is not one")
        body = ado.call("GET", ado.rm + f"release/releases/{args.release}", {"api-version": m.API})
        stages = [(env, env.get("deployPhasesSnapshot") or []) for env in body.get("environments") or []]  # nothing added: the release goes back as it was read
        return {"kind": "release", "label": f"release {body.get('id')} ({body.get('name')})", "body": body, "stages": stages,
                "put": lambda: ado.call("PUT", ado.rm + f"release/releases/{body.get('id')}", {"api-version": m.API}, body)}
    number = m.release_definition(ado, args.definition)
    body = ado.call("GET", ado.rm + f"release/definitions/{number}", {"api-version": m.API})
    stages = [(env, env.get("deployPhases") or []) for env in sorted(body.get("environments") or [], key=lambda one: one.get("rank") or 0)]
    return {"kind": "def", "label": f"release definition {body.get('id')} ({body.get('name')})", "body": body, "stages": stages,
            "put": lambda: put_definition(ado, body)}


def put_definition(ado, body: dict):
    """The one way a whole release definition is written back (Definitions - Update): with the revision it was read with, so a change made by someone else in between is refused.
    `step-add`, `step-set` (here) and `stage-add` (lib/ado_defedit.py) all write through it."""
    return ado.call("PUT", ado.rm + "release/definitions", {"api-version": m.API}, body)


def job_of(target: dict, args) -> tuple:
    """(where, the list of steps): the steps of the one job named by --stage and --job, or of the task group."""
    if target["kind"] == "taskgroup":
        return target["label"], target["body"].setdefault("tasks", [])
    names = [str(env.get("name")) for env, _ in target["stages"]]
    if not args.stage:
        raise m.Stop(f"say which stage: --stage <name>; the stages of {target['label']}: {', '.join(names) or 'none'}")
    found = [(env, phases) for env, phases in target["stages"] if str(env.get("name", "")).lower() == args.stage.lower()]
    if not found:
        raise m.Stop(f"{target['label']} has no stage {args.stage}; its stages: {', '.join(names) or 'none'}")
    env, phases = found[0]
    if target["kind"] == "release":
        status = str(env.get("status") or "undefined")
        if status in DEPLOYING:
            raise m.Stop(f"{env.get('name')} of {target['label']} is {status}: its steps cannot change while it deploys")
        if status not in EDITABLE:
            raise m.Stop(f"{env.get('name')} of {target['label']} was deployed already ({status}): a redeploy runs the steps it had. Change the definition (--def) and create a new release, "
                         f"or change a stage of this release that has not been deployed")
    jobs = list(phases)
    if not jobs:
        raise m.Stop(f"{env.get('name')} of {target['label']} has no job")
    if args.job:
        jobs = [phase for phase in jobs if str(phase.get("name", "")).lower() == args.job.lower()]
        if not jobs:
            raise m.Stop(f"{env.get('name')} has no job {args.job}; its jobs: {', '.join(str(phase.get('name')) for phase in phases)}")
    elif len(jobs) > 1:
        raise m.Stop(f"{env.get('name')} has {len(jobs)} jobs: say which with --job; its jobs: {', '.join(str(phase.get('name')) for phase in jobs)}")
    job = jobs[0]
    return f"{env.get('name')} / {job.get('name') or 'job'} of {target['label']}", job.setdefault("workflowTasks", [])


def numbered(steps: list) -> str:
    return ", ".join(f"#{index} {name_of(step)}" + (" (task group)" if group_id_of(step) else "") for index, step in enumerate(steps, 1)) or "no steps"


def find_step(ado, steps: list, text: str, where: str, cache: dict) -> int:
    """The index of the step named `text` (or `#N`). A name that is a step inside a task group the job uses is refused with the way to change it."""
    number = re.fullmatch(r"#(\d+)", text.strip())
    if number:
        index = int(number.group(1)) - 1
        if 0 <= index < len(steps):
            return index
        raise m.Stop(f"{where} has {len(steps)} steps, no {text}: {numbered(steps)}")
    found = [index for index, step in enumerate(steps) if name_of(step).lower() == text.strip().lower()]
    if len(found) == 1:
        return found[0]
    if len(found) > 1:
        raise m.Stop(f"{len(found)} steps of {where} are named {text}: say which with #N: {numbered(steps)}")
    for step in steps:
        group_id = group_id_of(step)
        if not group_id:
            continue
        group = group_of(ado, group_id, cache)
        if any(name_of(inner).lower() == text.strip().lower() for inner in group.get("tasks") or []):
            raise m.Stop(f"{text} is a step of task group {group.get('name') or group_id} (the step {name_of(step)} of {where}): change it with --taskgroup \"{group.get('name') or group_id}\"; "
                         f"that changes every pipeline that uses the task group (`--check` lists them)")
    raise m.Stop(f"{where} has no step {text}; its steps: {numbered(steps)}")


def inputs_set(step: dict, given: dict, allowed, what: str) -> list:
    """Puts each `given` input into the step; only a name in `allowed` (any case). The names changed, as the step has them."""
    names = {str(name).lower(): str(name) for name in allowed}
    wrong = [name for name in given if name.lower() not in names]
    if wrong:
        raise m.Stop(f"{what} has no input {', '.join(wrong)}; its inputs: {', '.join(sorted(names.values())) or 'none'}")
    inputs = step.setdefault("inputs", {})
    for name, value in given.items():
        inputs[names[name.lower()]] = str(value)
    return [names[name.lower()] for name in given]


def set_name(step: dict, name: str) -> None:
    step["displayName" if "displayName" in step or "task" in step else "name"] = name


# --- a task by its name -------------------------------------------------------------------------------------------------------------------------------------

def task_by_name(ado, text: str) -> dict:
    """The task definition `NAME` or `NAME@MAJOR` names: the newest version of that major (of the newest major without @)."""
    name, _, major = text.partition("@")
    if major and not re.fullmatch(r"\d+", major):
        raise m.Stop(f"--task {text}: the part after @ is the major version, a number (PowerShell@2)")
    rows = ado.call("GET", ado.org_url + "/_apis/distributedtask/tasks", {"api-version": m.API}).get("value") or []
    found = [row for row in rows if name.lower() in (str(row.get("name", "")).lower(), str(row.get("friendlyName", "")).lower())]
    if not found:
        near = sorted({str(row.get("name")) for row in rows if name.lower() in str(row.get("name", "")).lower() or name.lower() in str(row.get("friendlyName", "")).lower()})
        raise m.Stop(f"no task {name}" + (f"; tasks named like it: {', '.join(near[:20])}" if near else "") + ". `--like <step>` copies a step the pipeline has")
    ids = {str(row.get("id")) for row in found}
    if len(ids) > 1:
        raise m.Stop(f"{len(ids)} tasks are named {name}: " + "; ".join(sorted({f"{row.get('name')} ({row.get('friendlyName')}, by {row.get('author') or '?'})" for row in found}))
                     + ". `--like <step>` copies the step the pipeline already uses")
    def version(row):
        given = row.get("version") or {}
        return (int(given.get("major") or 0), int(given.get("minor") or 0), int(given.get("patch") or 0))
    majors = sorted({version(row)[0] for row in found})
    if major and int(major) not in majors:
        raise m.Stop(f"{found[0].get('name')} has no version {major}; its versions: {', '.join(str(one) for one in majors)}")
    pick = int(major) if major else majors[-1]
    return max((row for row in found if version(row)[0] == pick), key=version)


def new_task_step(task: dict, kind: str, name: str) -> dict:
    """A step of `task` (a task definition) as a job of a definition or a release has it, or as a task group has it."""
    major = int(((task.get("version") or {}).get("major")) or 0)
    inputs = {str(row.get("name")): str(row.get("defaultValue") if row.get("defaultValue") is not None else "") for row in task.get("inputs") or [] if row.get("name")}
    if kind == "taskgroup":
        return {"environment": {}, "displayName": name, "alwaysRun": False, "continueOnError": False, "condition": "succeeded()", "enabled": True, "timeoutInMinutes": 0,
                "retryCountOnTaskFailure": 0, "inputs": inputs, "task": {"id": str(task.get("id")), "versionSpec": f"{major}.*", "definitionType": "task"}}
    return {"environment": {}, "taskId": str(task.get("id")), "version": f"{major}.*", "name": name, "refName": "", "enabled": True, "alwaysRun": False, "continueOnError": False,
            "timeoutInMinutes": 0, "retryCountOnTaskFailure": 0, "definitionType": "task", "overrideInputs": {}, "condition": "succeeded()", "inputs": inputs}


# --- who else runs it -------------------------------------------------------------------------------------------------------------------------------------

def group_users(ado, group_id: str) -> str:
    """The release definitions (and their stages) whose jobs use the task group, in one line. Build pipelines and task groups inside task groups are not searched.
    It never says "none" on what it could not see: a list whose definitions carry no steps, or a list that may be cut, says so instead."""
    top = 1000
    try:
        rows = ado.call("GET", ado.rm + "release/definitions", {"$expand": "environments", "$top": top, "api-version": m.API}).get("value") or []
    except m.Stop as error:
        return f"could not list the release definitions that use it ({error}); look before approving"
    if rows and not any("deployPhases" in env for row in rows for env in row.get("environments") or []):
        return f"the list of {len(rows)} release definitions came without their steps, so who uses it is not known; look before approving"
    users = []
    for row in rows:
        stages = [str(env.get("name")) for env in row.get("environments") or []
                  if any(group_id_of(step) == group_id for phase in env.get("deployPhases") or [] for step in phase.get("workflowTasks") or [])]
        if stages:
            users.append(f"{row.get('name')} ({', '.join(stages)})")
    cut = f" (only the first {top} release definitions were read)" if len(rows) >= top else f" (of {len(rows)} release definitions)"
    return (("used by release definitions: " + "; ".join(users)) if users else "no release definition uses it") + cut


def after_words(ado, target: dict) -> str:
    if target["kind"] == "def":
        return "Every release created from now on has these steps; the releases already created keep theirs (`ado step-set --release <id>` changes one of them)."
    if target["kind"] == "release":
        return f"Only this release changes; its definition does not (`--def` changes the releases created after it). `ado release {target['body'].get('id')}` shows it after a deployment."
    return "Every pipeline that uses this task group has these steps from now on: " + group_users(ado, str(target["body"].get("id"))) + ". Build pipelines and task groups inside other task groups are not searched."


def finish(ado, target: dict, args, said: str, steps: list, marked: int, where: str) -> str:
    lines = [("check only, nothing written: " if args.check else "") + said, f"the steps of {where} now:" if not args.check else f"the steps of {where} would be:"]
    lines += [f"  #{index} {name_of(step)}" + (" (task group)" if group_id_of(step) else "") + ("" if step.get("enabled", True) else "  (disabled)") + ("   <- this one" if index - 1 == marked else "")
              for index, step in enumerate(steps, 1)]
    if not args.check:
        target["put"]()
    lines.append(after_words(ado, target))
    return "\n".join(lines)


# --- the commands -----------------------------------------------------------------------------------------------------------------------------------------

def step_add(ado, args) -> str:
    target = load(ado, args)
    where, steps = job_of(target, args)
    cache: dict = {}
    given = m.pairs(args.input, "--input")
    if args.like:
        source_steps = steps
        try:
            index = find_step(ado, steps, args.like, where, cache)
        except m.Stop:
            index, source_steps = like_elsewhere(ado, target, args.like, cache, where, steps)
        if not args.name:
            raise m.Stop("give the new step a name with --name: two steps with one name cannot be told apart")
        step = copy.deepcopy(source_steps[index])
        if target["kind"] != "taskgroup":
            step["refName"] = ""  # a reference name is unique in a job: the copy gets none
        set_name(step, args.name)
        changed = inputs_set(step, given, (step.get("inputs") or {}).keys(), f"the step {name_of(source_steps[index])}")
        origin = f"a copy of {name_of(source_steps[index])}" + ("" if source_steps is steps else " (from another stage)")
    else:
        task = task_by_name(ado, args.task)
        step = new_task_step(task, target["kind"], args.name or str(task.get("friendlyName") or task.get("name")))
        changed = inputs_set(step, given, (step.get("inputs") or {}).keys(), f"the task {task.get('name')}")
        origin = f"the task {task.get('name')}@{(task.get('version') or {}).get('major')}"
    if any(name_of(one).lower() == name_of(step).lower() for one in steps):
        raise m.Stop(f"{where} has a step named {name_of(step)} already: give the new one another --name")
    step["enabled"] = not args.disabled
    if args.first:
        at = 0
    elif args.last:
        at = len(steps)
    else:
        at = find_step(ado, steps, args.after or args.before, where, cache) + (1 if args.after else 0)
    steps.insert(at, step)
    inputs_text = ", ".join(name + "=" + step["inputs"][name] for name in changed)  # built apart: an f-string with its own quotes inside does not load before Python 3.12
    said = f"{where}: put in the step {name_of(step)} ({origin}" + (f"; inputs {inputs_text}" if changed else "") + ")" + (" turned off" if args.disabled else "")
    return finish(ado, target, args, said, steps, at, where)


def like_elsewhere(ado, target: dict, text: str, cache: dict, where: str, steps: list) -> tuple:
    """A step to copy that is not in this job: the one step of that name in another job of the same definition or release."""
    found = []
    for env, phases in target["stages"]:
        for phase in phases:
            tasks = phase.get("workflowTasks") or []
            found += [(index, tasks) for index, step in enumerate(tasks) if tasks is not steps and name_of(step).lower() == text.strip().lower()]
    if len(found) == 1:
        return found[0]
    if len(found) > 1:
        raise m.Stop(f"{len(found)} steps named {text} in other stages: copy one of this job, or write --stage of that one and add it there first")
    return find_step(ado, steps, text, where, cache), steps  # raises with this job's steps


def step_set(ado, args) -> str:
    target = load(ado, args)
    where, steps = job_of(target, args)
    index = find_step(ado, steps, args.step, where, {})
    step = steps[index]
    old_name = name_of(step)
    given = m.pairs(args.input, "--input")
    if not given and args.name is None and not args.enable and not args.disable:
        raise m.Stop("say what to change: --input K=V (more than once), --name, --enable or --disable")
    done = []
    if given:
        names = inputs_set(step, given, (step.get("inputs") or {}).keys(), f"the step {old_name}")
        done.append("inputs " + ", ".join(f"{name}={step['inputs'][name]}" for name in names))
    if args.name is not None:
        if any(name_of(one).lower() == args.name.lower() for number, one in enumerate(steps) if number != index):
            raise m.Stop(f"{where} has a step named {args.name} already")
        set_name(step, args.name)
        done.append(f"name {args.name}")
    if args.enable or args.disable:
        step["enabled"] = bool(args.enable)
        done.append("turned on" if args.enable else "turned off")
    return finish(ado, target, args, f"{where}: the step {old_name}: " + "; ".join(done), steps, index, where)
