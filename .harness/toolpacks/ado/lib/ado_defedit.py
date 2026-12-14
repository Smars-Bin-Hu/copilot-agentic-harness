"""The shape of a classic release definition, changed (smars-beta): `ado stage-add` puts a new stage into a definition as a copy of one of its stages (with its own variable values: `--var`),
`ado var-set` changes variables of a definition or of one of its stages, `ado def-clone` makes a new definition as a copy of one.

Both read the definition whole, build the new thing in memory and write it. `stage-add` writes the whole definition back (the same function `step-add` uses, with the revision it was read with);
`def-clone` creates a new definition (Definitions - Create). `--check` (written last) reads and says what would be written, and writes nothing: the gate lets it run as a read.
There is no delete.

This file lives in `lib/`, not in `bin/`: every file of `bin/` is a program on the agent's PATH. `bin/ado` loads it and hands itself over (`bind`), so the connection, the calls and `Stop` are the program's own.
"""

from __future__ import annotations

import copy
import re
import types

import ado_defview
import ado_steps

m = None  # the ado program (bin/ado), set by bind()

COPIES = (2, 10)  # --count: how many copies def-clone makes at most
DROPPED = ("id", "revision", "url", "_links", "createdBy", "createdOn", "modifiedBy", "modifiedOn", "lastRelease")  # what the server fills in: a definition that is created has none
ENV_DROPPED = ("id", "currentRelease", "badgeUrl")  # the same, in a stage


def bind(names: dict) -> None:
    """`names` are the globals of bin/ado (Stop, release_definition, ...), read once it has loaded them all."""
    global m
    m = types.SimpleNamespace(**names)


def register(add) -> None:
    one = add("stage-add", "put a new stage into a release definition as a copy of one of its stages (--like), after, before, first or last, with its start condition; held for the person's approval; --check (last) only says what would change")
    one.add_argument("--def", dest="definition", required=True, metavar="DEFINITION", help="a release definition, by id or name")
    one.add_argument("--like", required=True, metavar="STAGE", help="the stage to copy (its steps, variables, approvals, options)")
    one.add_argument("--name", required=True, help="the new stage's name")
    place = one.add_mutually_exclusive_group()
    place.add_argument("--after", metavar="STAGE", help="put it after this stage (the default: right after the stage copied)")
    place.add_argument("--before", metavar="STAGE", help="put it before this stage")
    place.add_argument("--first", action="store_true", help="as the first stage")
    place.add_argument("--last", action="store_true", help="as the last stage")
    one.add_argument("--start", default=None, metavar="WHEN", help="how it starts: after:<stage>, manual or release (the default: after the stage it is placed behind; as the first stage, with the release)")
    one.add_argument("--check", action="store_true", help="read and say what would change; write nothing")

    one.add_argument("--var", action="append", default=[], metavar="K=V", help="a variable's value in the new stage, more than once (a variable the copied stage or the definition has)")

    one = add("var-set", "change variables of a release definition (--def), or of one of its stages (--stage); a secret is never set here; held for the person's approval; --check (last) only says what would change")
    one.add_argument("--def", dest="definition", required=True, metavar="DEFINITION", help="a release definition, by id or name")
    one.add_argument("--stage", default="", help="the stage whose variables change (the definition's own when left out)")
    one.add_argument("--var", action="append", default=[], metavar="K=V", help="a new value of a variable that is there, more than once; with --stage also one of the definition: the stage then has its own value")
    one.add_argument("--new", action="append", default=[], metavar="K=V", help="a variable that is not there yet, more than once")
    one.add_argument("--check", action="store_true", help="read and say what would change; write nothing")

    one = add("def-clone", "create a new release definition as a copy of one (with no trigger and no schedule), or --count N copies; held for the person's approval; --check (last) only says what would change", "definition")
    one.add_argument("--name", required=True, help="the new definition's name (with --count: the start of each name, NAME-1 ... NAME-N)")
    one.add_argument("--folder", default=None, metavar="PATH", help="the folder of the copy (the original's folder when left out)")
    one.add_argument("--count", type=int, default=1, metavar="N", help=f"{COPIES[0]} to {COPIES[1]}: make N copies named NAME-1 ... NAME-N")
    one.add_argument("--check", action="store_true", help="read and say what would change; write nothing")


# --- what is copied ---------------------------------------------------------------------------------------------------------------------------------------

def clean_stage(env: dict) -> dict:
    """A stage as a new one: the ids the server hands out are gone (the stage's, its approvals', its deploy step's, its jobs', its gates'); every other id (an approver, a task, a variable group) is kept."""
    new = copy.deepcopy(env)
    for key in ENV_DROPPED:
        new.pop(key, None)
    for side in ("preDeployApprovals", "postDeployApprovals"):
        for approval in (new.get(side) or {}).get("approvals") or []:
            approval.pop("id", None)
    if isinstance(new.get("deployStep"), dict):
        new["deployStep"].pop("id", None)
    for phase in new.get("deployPhases") or []:
        if isinstance(phase, dict):
            phase.pop("id", None)
    for gates in ("preDeploymentGates", "postDeploymentGates"):
        if isinstance(new.get(gates), dict):
            new[gates].pop("id", None)
    return new


def secret_names(variables) -> list:
    return [str(key) for key, value in (variables or {}).items() if (value or {}).get("isSecret")]


def secrets_text(body: dict, stages: list) -> str:
    """The secret variables of the copy, by name only: Azure DevOps never gives back a secret's value, so the copy has them empty."""
    lines = []
    if secret_names(body.get("variables")):
        lines.append("  definition: " + ", ".join(secret_names(body.get("variables"))))
    lines += [f"  stage {env.get('name')}: " + ", ".join(secret_names(env.get("variables"))) for env in stages if secret_names(env.get("variables"))]
    return "secret variables to fill in by hand (Azure DevOps does not return a secret's value, so the copy has them with no value; set them in the definition's Variables):\n" + "\n".join(lines) if lines else ""


def read_definition(ado, text: str) -> dict:
    return ado.call("GET", ado.rm + f"release/definitions/{m.release_definition(ado, text)}", {"api-version": m.API})


def find_stage(stages: list, text: str, what: str, where: str) -> int:
    found = [index for index, env in enumerate(stages) if str(env.get("name", "")).lower() == str(text).strip().lower()]
    if not found:
        raise m.Stop(f"{where} has no stage {text} ({what}); its stages: {', '.join(str(env.get('name')) for env in stages) or 'none'}")
    return found[0]


def start_conditions(start, behind, stages: list, where: str) -> tuple:
    """(conditions, how it reads): `start` is None (the default), manual, release or after:<stage>; `behind` is the stage the new one is placed behind, or None."""
    if start is None:
        start = f"after:{behind}" if behind else "release"
    text = str(start).strip()
    if text.lower() == "manual":
        return [], "manual (no condition: it is deployed by hand)"
    if text.lower() == "release":
        return [{"name": "ReleaseStarted", "conditionType": "event", "value": ""}], "when the release is created"
    if text.lower().startswith("after:"):
        name = text[6:].strip()
        index = find_stage(stages, name, "--start after:", where)
        real = str(stages[index].get("name"))
        return [{"name": real, "conditionType": "environmentState", "value": "4"}], f"after {real} has succeeded"
    raise m.Stop(f"--start {start}: say after:<stage>, manual or release")


# --- variables --------------------------------------------------------------------------------------------------------------------------------------------

def put_variables(holder: dict, given: dict, above: dict, where: str, new: bool = False) -> list:
    """Sets `given` in `holder["variables"]` and says each change. A name that is neither there nor `above` (the definition's, for a stage) is a slip of the pen unless it comes with --new."""
    lines = []
    if holder.get("variables") is None:
        holder["variables"] = {}
    have = holder["variables"]
    for name, value in given.items():
        real = next((key for key in have if key.lower() == name.lower()), None)
        over = next((key for key in above if key.lower() == name.lower()), None)
        if any((group.get(key) or {}).get("isSecret") for group, key in ((have, real), (above, over)) if key):
            raise m.Stop(f"{name} of {where} is a secret variable: its value is never put on a command line. The person sets it in Azure DevOps")
        if ado_defview.SECRET.search(name) and ado_defview.shown(name, value) != value:
            raise m.Stop(f"the name {name} says it is a secret: its value is never put on a command line. The person adds it in Azure DevOps as a secret variable")
        if new and real:
            raise m.Stop(f"{where} has a variable {real} already: change it with --var")
        if not new and not real and not over:
            raise m.Stop(f"{where} has no variable {name}; its variables: {', '.join(sorted({*have, *above}, key=str.lower)) or 'none'}. A variable that is not there yet: --new {name}=<value>")
        key = real or over or name
        if real:
            lines.append(f"  {key}: {have[key].get('value')} -> {value}")
            have[key]["value"] = value
        else:
            lines.append(f"  {key}: {value}  (" + (f"its own value here; the definition has {above[over].get('value')})" if over else "new)"))
            have[key] = {"value": value}
    return lines


# --- the commands -----------------------------------------------------------------------------------------------------------------------------------------

def stage_add(ado, args) -> str:
    ado_steps.no_hidden_check(args)
    body = read_definition(ado, args.definition)
    where = f"release definition {body.get('id')} ({body.get('name')})"
    stages = sorted(body.get("environments") or [], key=lambda one: one.get("rank") or 0)
    wanted = str(args.name).strip()
    if not wanted:
        raise m.Stop("give the new stage a name with --name")
    if any(str(env.get("name", "")).lower() == wanted.lower() for env in stages):
        raise m.Stop(f"{where} has a stage named {wanted} already: give the new one another --name")
    source = find_stage(stages, args.like, "--like", where)
    if args.first:
        at = 0
    elif args.last:
        at = len(stages)
    elif args.before:
        at = find_stage(stages, args.before, "--before", where)
    else:
        at = find_stage(stages, args.after, "--after", where) + 1 if args.after else source + 1
    behind = str(stages[at - 1].get("name")) if at > 0 else None
    conditions, reads = start_conditions(args.start, behind, stages, where)
    new = clean_stage(stages[source])
    new["name"] = wanted
    new["conditions"] = conditions
    given = m.pairs(args.var, "--var")
    changed = put_variables(new, given, body.get("variables") or {}, f"the new stage {wanted}")
    same = [name for name, value in (new.get("variables") or {}).items() if not (value or {}).get("isSecret") and name.lower() not in {one.lower() for one in given}]
    new["schedules"] = []  # a copy never starts by a clock: the stage copied keeps its schedule, the new one has none
    stages.insert(at, new)
    for rank, env in enumerate(stages, 1):
        env["rank"] = rank
    body["environments"] = stages
    secrets = secret_names(new.get("variables"))
    if not args.check:
        ado_steps.put_definition(ado, body)
    lines = [("check only, nothing written: " if args.check else "") + f"{where}: put in the stage {wanted} (a copy of {stages[source if source < at else source + 1].get('name')}: its steps, variables, approvals and options), starts {reads}",
             "the stages of " + where + (" would be:" if args.check else " now:")]
    lines += [f"  {env.get('rank')} {env.get('name')}" + ("   <- this one" if index == at else "") for index, env in enumerate(stages)]
    if changed:
        lines += ["variables of the new stage:"] + changed
    if same:
        lines.append(f"variables with the same value as in {args.like}: " + ", ".join(same) + " (`--var NAME=VALUE` gives the new stage its own; a server or a database that stays the same means it deploys to the same place)")
    if secrets:
        lines.append("secret variables of the new stage, with no value (Azure DevOps does not return a secret's value; fill them in by hand): " + ", ".join(secrets))
    lines.append("The new stage has no schedule (the stage copied keeps its own).")
    lines.append("The other stages keep their own start conditions, so a stage that started after "
                 + (behind or "the release") + " still does; change that stage's start if the new one should come between. Every release created from now on has the new stage; releases already created do not.")
    return "\n".join(lines)


def var_set(ado, args) -> str:
    ado_steps.no_hidden_check(args)
    body = read_definition(ado, args.definition)
    where = f"release definition {body.get('id')} ({body.get('name')})"
    holder, above = body, {}
    if args.stage:
        stages = body.get("environments") or []
        holder, above = stages[find_stage(stages, args.stage, "--stage", where)], body.get("variables") or {}
        where = f"{holder.get('name')} of {where}"
    changed, added = m.pairs(args.var, "--var"), m.pairs(args.new, "--new")
    if not changed and not added:
        raise m.Stop("say what to change: --var NAME=VALUE (a variable that is there) or --new NAME=VALUE, each more than once")
    own = [] if args.stage else [f"{env.get('name')} ({key})" for env in body.get("environments") or [] for key in env.get("variables") or {} if key.lower() in {name.lower() for name in {**changed, **added}}]
    lines = put_variables(holder, changed, above, where) + put_variables(holder, added, {}, where, new=True)
    if not args.check:
        ado_steps.put_definition(ado, body)
    lines = [("check only, nothing written: " if args.check else "") + f"variables of {where}:"] + lines
    if own:
        lines.append("look: these stages have a value of their own, which does not change: " + ", ".join(own))
    lines.append("Every release created from now on has these values; the releases already created keep theirs (`ado release-set <release> --env <stage> --var NAME=VALUE` changes one of them).")
    return "\n".join(lines)


def clone_body(source: dict, name: str, folder) -> dict:
    new = copy.deepcopy(source)
    for key in DROPPED:
        new.pop(key, None)
    new["name"] = name
    if folder:
        new["path"] = folder
    new["triggers"] = []  # a copy never starts by itself
    new["environments"] = [dict(clean_stage(env), schedules=[]) for env in sorted(source.get("environments") or [], key=lambda one: one.get("rank") or 0)]
    return new


def folder_path(text) -> str:
    if text is None:
        return ""
    cleaned = "\\" + "\\".join(part for part in re.split(r"[\\/]+", str(text)) if part)
    return cleaned


def def_clone(ado, args) -> str:
    ado_steps.no_hidden_check(args)
    base = str(args.name).strip()
    if not base:
        raise m.Stop("give the copy a name with --name")
    if not (COPIES[0] <= args.count <= COPIES[1]) and args.count != 1:
        raise m.Stop(f"--count takes {COPIES[0]} to {COPIES[1]} (leave it out for one copy)")
    source = read_definition(ado, args.definition)
    wanted = [f"{base}-{number}" for number in range(1, args.count + 1)] if args.count > 1 else [base]
    taken = {str(row.get("name", "")).lower() for name in wanted for row in m.release_definition_names(ado, name)}
    clash = [name for name in wanted if name.lower() in taken]
    if clash:
        raise m.Stop(f"a release definition named {', '.join(clash)} exists already: nothing was written; give another --name")
    folder = folder_path(args.folder) if args.folder is not None else None
    stages = sorted(source.get("environments") or [], key=lambda one: one.get("rank") or 0)
    bodies = [clone_body(source, name, folder) for name in wanted]
    made = []
    if not args.check:
        for body in bodies:
            try:
                made.append(ado.call("POST", ado.rm + "release/definitions", {"api-version": m.API}, body))
            except m.Stop as stopped:  # say what exists by now: a second try with the same names would be refused for them
                done = ", ".join(f"{row.get('id')} ({row.get('name')})" for row in made) or "none"
                raise m.Stop(f"{body['name']} was not created: {stopped}\ncreated before it: {done}") from None
    lines = [("check only, nothing written: " if args.check else "") + f"release definition {source.get('id')} ({source.get('name')}): " + ("would be copied " if args.check else "copied ")
             + f"{len(wanted)} time(s), as " + ", ".join(wanted) + f", in folder {bodies[0].get('path') or chr(92)}"]
    if made:
        lines.append("created: " + ", ".join(f"{row.get('id')} ({row.get('name')})" for row in made))
    lines.append(f"the copy has the stages {', '.join(str(env.get('name')) for env in stages)} with their steps, variables, approvals and options.")
    lines.append("The copy has no trigger and no schedule: " + "the definition's triggers and every stage's schedules are emptied" + ", so that it never starts by itself. Turn them on in Azure DevOps when it should run.")
    lines.append("The copy deploys to the same places as the original: it has the same variables, variable groups, service connections and agent pools. "
                 "Before a release of the copy is created, change what must differ (a server, a database, a folder), or it writes where the original writes.")
    lines.append(secrets_text(source, stages) or "no secret variable to fill in.")
    return "\n".join(lines)
