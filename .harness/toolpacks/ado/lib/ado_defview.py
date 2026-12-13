"""A classic release definition, read in parts (smars-beta): `ado release-steps`.

`ado release-def --inputs` prints every step of every stage with each input cut at 160 characters: a definition of six stages and 390 steps is thousands of lines
that say six times nearly the same, and an inline script is never whole. This command gives the same definition in the parts a reader needs:

  ado release-steps <definition>                    one block per stage: how it starts, who approves, how many steps; a stage whose steps equal an earlier
                                                    stage's says so, one that differs a little lists only the differences
  ado release-steps <definition> --stage NAME       the steps of one stage, numbered per job (`#N`, as `step-set --step` counts them); the steps that are
                                                    turned off are one line (--all lists them like the others); --inputs adds each input, cut at 160 characters
  ado release-steps <definition> --stage NAME --step '#N'   one step whole: its task, its condition and every input, not cut (an inline script in full);
                                                    a task group with the steps inside it
  ado release-steps <definition> --stage NAME --files   the files each step names in its inputs (a script, a SQL file, a package): where to look in the repository
  ado release-steps <definition> --snapshot --out FILE  the revision and one mark per step, as JSON: kept beside what was written about the definition
  ado release-steps <definition> --since FILE       what changed since that snapshot: steps put in, taken out, changed, turned on or off; approvals; task groups
  --out FILE                                        writes what would be printed into FILE and prints one line

It only reads. A variable's value is never printed here (`release-def --values` does that); an input is printed as the definition holds it.

This file lives in `lib/`, not in `bin/` (every file of `bin/` is a program on the agent's PATH). `bin/ado` loads it and hands itself over (`bind`).
"""

import difflib
import hashlib
import json
import re
import time
import types
from pathlib import Path

CUT = 160  # characters of an input in a list; --step prints it whole
NEAR = 0.6  # two stages whose steps match at least this much are shown as one and its differences
DIFFS = 40  # lines of differences a stage shows in the overview before it points at --stage

m = None  # the ado program (bin/ado), set by bind()


def bind(names: dict) -> None:
    """`names` are the globals of bin/ado (Stop, API, release_definition, approvers, ...), read once it has loaded them all."""
    global m
    m = types.SimpleNamespace(**names)


def register(add) -> None:
    one = add("release-steps", "a release definition in parts: an overview that folds stages with the same steps, the steps of one stage (--stage), one step whole with every input (--step)", "id")
    one.add_argument("--stage", default=None, help="the steps of this stage (its name, any case)")
    one.add_argument("--job", default=None, help="with --step, the job of the stage when it has several (its name, or its number)")
    one.add_argument("--step", default=None, help="with --stage: one step whole, by its name or #N (the Nth step of the job); a step inside a task group is #N.K")
    one.add_argument("--inputs", action="store_true", help="with --stage: each step's inputs, cut at 160 characters")
    one.add_argument("--all", action="store_true", help="with --stage: list the steps that are turned off like the others")
    one.add_argument("--out", default=None, metavar="FILE", help="write the answer into this file and print one line")
    one.add_argument("--files", action="store_true", help="with --stage: the files each step names in its inputs (scripts, SQL, packages), to find them in the repository")
    one.add_argument("--snapshot", action="store_true", help="the definition as a small JSON: its revision and one mark per step, to keep beside what was written about it (with --out)")
    one.add_argument("--since", default=None, metavar="FILE", help="what changed in the definition since the snapshot in this file")


# --- reading ----------------------------------------------------------------------------------------------------------------------------------------------

def task_group(ado, task_id, groups: dict) -> dict:
    if task_id not in groups:
        try:
            found = ado.call("GET", ado.api + f"distributedtask/taskgroups/{task_id}", {"api-version": m.API}).get("value") or []
            groups[task_id] = found[0] if found else {}
        except m.Stop:
            groups[task_id] = {}
    return groups[task_id]


def row_of(ado, task: dict, number: str, job: str, groups: dict, depth: int = 0) -> dict:
    """One step as this file shows it; the steps of a task group hang under it (`inside`), two levels deep at most, as `release-def` unfolds them."""
    ref = task.get("task") or {}
    kind = task.get("definitionType") or ref.get("definitionType") or "task"
    task_id = str(task.get("taskId") or ref.get("id") or "")
    row = {"n": number, "job": job, "name": str(task.get("name") or task.get("displayName") or "?"), "on": bool(task.get("enabled", True)),
           "when": str(task.get("condition") or ""), "kind": kind, "task": task_id, "version": str(task.get("version") or ref.get("versionSpec") or ""),
           "inputs": {key: value for key, value in (task.get("inputs") or {}).items() if value not in ("", None)},
           "keeps_going": bool(task.get("continueOnError")), "timeout": task.get("timeoutInMinutes"), "group": "", "inside": []}
    if kind == "metaTask" and depth < 2:
        group = task_group(ado, task_id, groups)
        row["group"] = str(group.get("name") or task_id)
        row["inside"] = [row_of(ado, inner, f"{number}.{index}", job, groups, depth + 1) for index, inner in enumerate(group.get("tasks") or [], 1)]
    return row


def jobs_of(ado, env: dict, groups: dict) -> list:
    """[(job name, [rows])] of a stage, in order; a step's number is its place in its job, counted with the steps that are off."""
    out = []
    for at, phase in enumerate(env.get("deployPhases") or [], 1):
        name = str(phase.get("name") or f"job {at}")
        out.append((name, [row_of(ado, task, str(index), name, groups) for index, task in enumerate(phase.get("workflowTasks") or [], 1)]))
    return out


def flat(jobs: list) -> list:
    return [row for _name, rows in jobs for row in rows]


def same_key(row: dict) -> tuple:
    """What makes two steps of two stages the same step: the job, the name, the task."""
    return (row["job"].lower(), row["name"].lower(), row["task"], row["version"])


def whole_key(row: dict) -> str:
    """Everything of a step that a reader would call a difference, the steps inside a task group too."""
    return json.dumps([same_key(row), row["on"], row["when"], row["keeps_going"], sorted(row["inputs"].items()), [whole_key(inner) for inner in row["inside"]]], sort_keys=True, default=str)


def label(row: dict, many_jobs: bool) -> str:
    return (f"{row['job']} " if many_jobs else "") + f"#{row['n']} {row['name']}"


def differences(base: list, other: list, many_jobs: bool) -> list:
    """What `other` (the steps of a stage) has that `base` (those of an earlier stage) has not, as lines."""
    lines = []
    left, right = [same_key(row) for row in base], [same_key(row) for row in other]
    for tag, a0, a1, b0, b1 in difflib.SequenceMatcher(None, left, right, autojunk=False).get_opcodes():
        if tag == "equal":
            for old, new in zip(base[a0:a1], other[b0:b1]):
                if whole_key(old) == whole_key(new):
                    continue
                said = []
                if old["on"] != new["on"]:
                    said.append("on here, off there" if new["on"] else "off here, on there")
                if old["when"] != new["when"]:
                    said.append(f"when {new['when'] or 'succeeded()'}")
                keys = sorted(key for key in set(old["inputs"]) | set(new["inputs"]) if old["inputs"].get(key) != new["inputs"].get(key))
                if keys:
                    said.append("inputs differ: " + ", ".join(keys))
                if [whole_key(inner) for inner in old["inside"]] != [whole_key(inner) for inner in new["inside"]] and not said:
                    said.append("the task group's steps differ")
                lines.append(f"~ {label(new, many_jobs)}: " + ("; ".join(said) or "differs"))
            continue
        lines += [f"- {label(row, many_jobs)} (not here)" for row in base[a0:a1]]
        lines += [f"+ {label(row, many_jobs)}" + ("" if row["on"] else " (off)") for row in other[b0:b1]]
    return lines


def likeness(base: list, other: list) -> float:
    return difflib.SequenceMatcher(None, [same_key(row) for row in base], [same_key(row) for row in other], autojunk=False).ratio()


# --- printing ---------------------------------------------------------------------------------------------------------------------------------------------

def starts(env: dict) -> str:
    after = [entry.get("name") for entry in env.get("conditions") or [] if entry.get("conditionType") in (2, "environmentState")]
    if after:
        return "after " + ", ".join(str(one) for one in after)
    return "when a release starts" if any(entry.get("name") == "ReleaseStarted" for entry in env.get("conditions") or []) else "by hand"


def counts(rows: list) -> str:
    off = sum(1 for row in rows if not row["on"])
    groups = sum(1 for row in rows if row["group"])
    return f"{len(rows)} steps" + (f", {off} off" if off else "") + (f", {groups} task groups" if groups else "")


def shown(key: str, value):
    """An input's value, unless its name says it is a secret written into the step by hand (a secret belongs in a variable: `$(Name)` is shown)."""
    if SECRET.search(str(key)) and not re.match(r"^\s*\$\([^)]*\)\s*$", str(value)):
        return "(not shown: its name says it is a secret)"
    return INSIDE.sub(lambda found: found.group(1) + "***", value) if isinstance(value, str) else value


def step_line(row: dict, pad: str, inputs: bool) -> list:
    mark = "" if row["on"] else "  (off)"
    when_text = f"  when {row['when']}" if row["when"] and row["when"] != "succeeded()" else ""
    group = f"  (task group {row['group']})" if row["group"] else ""
    lines = [f"{pad}#{row['n']} {row['name']}{group}{mark}{when_text}"]
    if inputs:
        for key, value in row["inputs"].items():
            text = " ".join(str(shown(key, value)).split())
            lines.append(f"{pad}    {key} = {text[:CUT]}" + (f" … ({len(str(value))} characters: --step '#{row['n']}')" if len(text) > CUT else ""))
    for inner in row["inside"]:
        lines += step_line(inner, pad + "    ", inputs)
    return lines


def stage_text(found: dict, env: dict, jobs: list, args) -> str:
    rows = flat(jobs)
    lines = [f"release definition {found.get('id')}  {found.get('name')}  revision {found.get('revision')}",
             f"stage {env.get('name')}  starts {starts(env)}  {counts(rows)}",
             f"approvals before: {m.approvers(env.get('preDeployApprovals'))}   after: {m.approvers(env.get('postDeployApprovals'))}"]
    for name, steps in jobs:
        lines.append(f"{name}")
        shown = steps if args.all else [row for row in steps if row["on"]]
        for row in shown:
            lines += step_line(row, "  ", args.inputs)
        off = [row for row in steps if not row["on"]]
        if off and not args.all:
            lines.append("  off: " + ", ".join(f"#{row['n']} {row['name']}" for row in off) + "  (--all lists them)")
        if not steps:
            lines.append("  -")
    lines.append(f"one step whole: ado release-steps {found.get('id')} --stage \"{env.get('name')}\" --step '#N'")
    return "\n".join(lines)


def find_step(jobs: list, args) -> dict:
    picked = jobs
    if args.job:
        picked = [(name, rows) for at, (name, rows) in enumerate(jobs, 1) if args.job.lower() == name.lower() or args.job == str(at)]
        if not picked:
            raise m.Stop(f"no job {args.job} in this stage; its jobs: " + ", ".join(name for name, _rows in jobs))
    every = []
    for _name, rows in picked:
        for row in rows:
            every.append(row)
            every += row["inside"] + [deep for inner in row["inside"] for deep in inner["inside"]]
    wanted = args.step.strip()
    if wanted.startswith("#"):
        hits = [row for row in every if row["n"] == wanted[1:]]
    else:
        hits = [row for row in every if row["name"].lower() == wanted.lower()]
    if not hits:
        raise m.Stop(f"no step {wanted} here. The steps: " + "; ".join(f"#{row['n']} {row['name']}" for _name, rows in picked for row in rows)[:1500])
    if len(hits) > 1:
        raise m.Stop(f"{len(hits)} steps match {wanted}: " + "; ".join(f"{row['job']} #{row['n']} {row['name']}" for row in hits) + ". Say which with --job, or by its number (#N)")
    return hits[0]


def step_text(found: dict, env: dict, row: dict, depth: int = 0) -> str:
    pad = "  " * depth
    lines = []
    if not depth:
        lines.append(f"release definition {found.get('id')}  {found.get('name')}  revision {found.get('revision')}  stage {env.get('name')}  job {row['job']}")
    lines.append(f"{pad}#{row['n']} {row['name']}" + ("" if row["on"] else "  (off)"))
    lines.append(f"{pad}  " + (f"task group {row['group']}" if row["group"] else f"task {row['task']}") + (f"  version {row['version']}" if row["version"] else ""))
    lines.append(f"{pad}  when {row['when'] or 'succeeded()'}" + ("  goes on after an error" if row["keeps_going"] else "") + (f"  timeout {row['timeout']} min" if row["timeout"] else ""))
    for key, value in row["inputs"].items():
        text = str(value)
        if "\n" in text.strip():
            lines.append(f"{pad}  {key} =")
            lines += [f"{pad}    | {line}" for line in text.splitlines()]
        else:
            lines.append(f"{pad}  {key} = {text}")
    if not row["inputs"]:
        lines.append(f"{pad}  (no inputs set)")
    for inner in row["inside"]:
        lines.append(step_text(found, env, inner, depth + 1))
    return "\n".join(lines)


def overview(ado, found: dict, envs: list, groups: dict) -> str:
    lines = [f"release definition {found.get('id')}  {found.get('name')}  revision {found.get('revision')}  folder {found.get('path') or chr(92)}", "artifacts"]
    for art in found.get("artifacts") or []:
        ref = art.get("definitionReference") or {}
        source = (ref.get("definition") or {}).get("name") or (ref.get("repository") or {}).get("name") or ""
        branch = (ref.get("defaultVersionBranch") or {}).get("name") or ""
        lines.append(f"  {art.get('alias')}  {art.get('type')}  {source}" + (f"  branch {branch}" if branch else "") + ("  (primary)" if art.get("isPrimary") else ""))
    if not found.get("artifacts"):
        lines.append("  -")
    lines.append("variables  " + m.variables_text(found.get("variables") or {}, False))
    lines.append("groups     " + m.group_names(ado, found.get("variableGroups")))
    lines.append("stages")
    seen = []  # (name, rows) of the stages whose steps were listed as their own
    for env in envs:
        jobs = jobs_of(ado, env, groups)
        rows = flat(jobs)
        many_jobs = len(jobs) > 1
        lines.append(f"  {env.get('rank')}. {env.get('name')}  starts {starts(env)}  {counts(rows)}")
        lines.append(f"     approvals before: {m.approvers(env.get('preDeployApprovals'))}   after: {m.approvers(env.get('postDeployApprovals'))}")
        if env.get("variables"):
            lines.append("     variables " + m.variables_text(env.get("variables"), False))
        if env.get("variableGroups"):
            lines.append("     groups    " + m.group_names(ado, env.get("variableGroups")))
        best = max(seen, key=lambda one: likeness(one[1], rows), default=None) if rows else None
        if best and [whole_key(row) for row in best[1]] == [whole_key(row) for row in rows]:
            lines.append(f"     steps: the same as {best[0]}")
        elif best and likeness(best[1], rows) >= NEAR:
            diffs = differences(best[1], rows, many_jobs)
            lines.append(f"     steps: as {best[0]}, with {len(diffs)} differences (~ changed, + only here, - only in {best[0]})")
            lines += [f"       {line}" for line in diffs[:DIFFS]]
            if len(diffs) > DIFFS:
                lines.append(f"       … {len(diffs) - DIFFS} more: ado release-steps {found.get('id')} --stage \"{env.get('name')}\"")
        else:
            lines.append(f"     steps: its own; ado release-steps {found.get('id')} --stage \"{env.get('name')}\"")
            seen.append((str(env.get("name")), rows))
    return "\n".join(lines)


# --- the files a step names; a snapshot and what changed since ---------------------------------------------------------------------------------------------

FILE = re.compile(r"""(?:\$\([\w.]+\)|[^\s"'=;,|<>()])+\.(?:sql|py|ps1|psm1|sh|cmd|bat|dacpac|ispac|dtsx|json|ya?ml|xml|config|zip|csv|jar|whl|ipynb)(?![\w.])""", re.IGNORECASE)


def files_of(row: dict) -> list:
    seen: list = []
    for value in row["inputs"].values():
        for name in FILE.findall(str(value)):
            name = re.sub(r"//[^/@]*@", "//", name)  # a name and a password in an address
            if name not in seen:
                seen.append(name)
    for inner in [one for one in row["inside"] if one["on"]]:
        seen += [name for name in files_of(inner) if name not in seen]
    return seen


def files_text(found: dict, env: dict, jobs: list) -> str:
    lines = [f"release definition {found.get('id')}  {found.get('name')}  revision {found.get('revision')}  stage {env.get('name')}: the files its steps name"]
    for job, rows in jobs:
        lines.append(job)
        named = [(row, files_of(row)) for row in rows if row["on"]]
        lines += [f"  #{row['n']} {row['name']}: " + ", ".join(names) for row, names in named if names]
        without = [f"#{row['n']}" for row, names in named if not names]
        if without:
            lines.append("  no file named: " + " ".join(without))
    return "\n".join(lines)


def mark(row: dict) -> str:
    return hashlib.sha1(whole_key(row).encode("utf-8")).hexdigest()[:12]


def source_name(art: dict) -> str:
    """Where an artifact is from, as the definition names it: a build, a repository, a feed."""
    ref = art.get("definitionReference") or {}
    return str((ref.get("definition") or {}).get("name") or (ref.get("repository") or {}).get("name") or "")


def snapshot(ado, found: dict, envs: list, groups: dict) -> dict:
    stages = {}
    for env in envs:
        rows = flat(jobs_of(ado, env, groups))
        stages[str(env.get("name"))] = {"starts": starts(env), "before": m.approvers(env.get("preDeployApprovals")), "after": m.approvers(env.get("postDeployApprovals")),
                                        "steps": [{"n": row["n"], "job": row["job"], "name": row["name"], "on": row["on"], "mark": mark(row)} for row in rows]}
    return {"definition": found.get("id"), "name": found.get("name"), "revision": found.get("revision"), "read": time.strftime("%Y-%m-%d", time.gmtime()),
            "variables": sorted(found.get("variables") or {}), "stages": stages, "artifacts": {str(art.get("alias") or ""): source_name(art) for art in found.get("artifacts") or []},
            "task_groups": {str(group.get("name") or key): group.get("revision") for key, group in sorted(groups.items(), key=lambda pair: str(pair[0])) if group}}


def since_text(old: dict, new: dict) -> str:
    """What differs between two snapshots, a line each; the first line says whether anything does."""
    head = f"release definition {new['definition']}  {new['name']}: revision {old.get('revision')} (read {old.get('read')}) -> revision {new['revision']}"
    lines: list = []
    was, now = old.get("stages") or {}, new["stages"]
    for name in was:
        if name not in now:
            lines.append(f"  stage {name}: gone")
    for name, stage in now.items():
        if name not in was:
            lines.append(f"  stage {name}: new, {len(stage['steps'])} steps")
            continue
        before = was[name]
        for key, word in (("starts", "starts"), ("before", "approvals before"), ("after", "approvals after")):
            if before.get(key) != stage[key]:
                lines.append(f"  stage {name}: {word}: {before.get(key)} -> {stage[key]}")
        left, right = before.get("steps") or [], stage["steps"]
        keys = lambda rows: [(row.get("job"), row.get("name")) for row in rows]  # noqa: E731 - one use
        for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, keys(left), keys(right), autojunk=False).get_opcodes():
            if tag == "equal":
                for a, b in zip(left[i1:i2], right[j1:j2]):
                    if a.get("mark") != b["mark"]:
                        lines.append(f"  stage {name}: ~ #{b['n']} {b['name']}: " + ("turned on" if b["on"] and not a.get("on") else "turned off" if a.get("on") and not b["on"] else "changed"))
                continue
            lines += [f"  stage {name}: - {row.get('name')} (was #{row.get('n')})" for row in left[i1:i2]]
            lines += [f"  stage {name}: + #{row['n']} {row['name']}" for row in right[j1:j2]]
    for key, word in (("variables", "variable"),):
        gone, more = sorted(set(old.get(key) or []) - set(new[key])), sorted(set(new[key]) - set(old.get(key) or []))
        lines += [f"  {word} {one}: gone" for one in gone] + [f"  {word} {one}: new" for one in more]
    if isinstance(old.get("artifacts"), dict):  # a snapshot of before 0.6.0-smars.5 has none
        lines += [f"  artifact {one}: from {old['artifacts'].get(one) or 'nothing'} -> {new['artifacts'].get(one) or 'nothing'}"
                  for one in sorted({*old["artifacts"], *new["artifacts"]}) if old["artifacts"].get(one) != new["artifacts"].get(one)]
    groups_was = old.get("task_groups") or {}
    for name, revision in new["task_groups"].items():
        if name in groups_was and groups_was[name] != revision:
            lines.append(f"  task group {name}: revision {groups_was[name]} -> {revision}")
    if not lines:
        return head + "\nnothing changed: what was written about it still holds"
    return head + f"\n{len(lines)} changes (~ a step that differs, + a new step, - a step taken out):\n" + "\n".join(lines)


KEPT_OUT = {".harness", ".github", ".copilot-harness", ".git", ".claude", ".vscode"}  # folders --out never writes into
KEPT_FILES = {"agents.md", "claude.md", "readme.md", "package.json", "requirements.txt"}
SECRET = re.compile(r"passw|pwd|secret|token|credential|(?:api|access|account|private|shared|storage)[_-]?key", re.IGNORECASE)
INSIDE = re.compile(r"((?:password|passwd|pwd|secret|token|access_?key|account_?key|shared_?access_?key|api_?key|sig)[\"']?\s*[=:]\s*|--?(?:password|pwd|secret|token|api-?key)\s+)(?!\$\()(\"[^\"]*\"|'[^']*'|[^;\s&\"']+)", re.IGNORECASE)  # a connection string, an argument
NOTES = {"", ".txt", ".log", ".md", ".json", ".csv"}  # what an answer or a log is saved as; nothing that a tool runs or reads by its name


def place(name: str) -> Path:
    """Where --out may write: the gate lets these commands run as reads, so the file they write must not be a way to write over the harness, the repository's settings or a file outside the folder the program runs in."""
    target = Path(name).resolve()
    try:
        inside = target.relative_to(Path.cwd().resolve())
    except ValueError:
        raise m.Stop(f"--out {name}: only into this folder or below it (the task folder is the place)") from None
    if {part.lower() for part in inside.parts} & KEPT_OUT or target.name.lower() in KEPT_FILES:
        raise m.Stop(f"--out {name}: not into a folder of the harness or of a tool (.harness, .github, .git, .claude, .vscode), and not over {target.name}. Write it into the task folder")
    if inside.parts[:1] != (".workspace",):  # the tasks' own folder takes any name
        if any(part.startswith(".") for part in inside.parts) or target.suffix.lower() not in NOTES:
            raise m.Stop(f"--out {name}: outside .workspace only a .txt, .log, .md, .json or .csv file, not in a hidden folder. Write it into the task folder")
        if target.exists():
            raise m.Stop(f"--out {name}: that file is there already and is not written over. Give another name, or write into the task folder")
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def write_out(name: str, text: str) -> str:
    place(name).write_text(text + "\n", encoding="utf-8")
    return f"wrote {len(text.splitlines())} lines to {name}"


def names_only(found: dict) -> dict:
    """The definition as JSON without a variable's value: each `variables` (the definition's, a stage's) becomes the list of its names."""
    def walk(node):
        if isinstance(node, dict):
            return {key: sorted(value) if key == "variables" and isinstance(value, dict) else walk(value) for key, value in node.items()}
        return [walk(one) for one in node] if isinstance(node, list) else node
    return walk(found)


def release_steps(ado, args) -> str:
    found = ado.call("GET", ado.rm + f"release/definitions/{m.release_definition(ado, args.id)}", {"api-version": m.API})
    envs = sorted((one for one in found.get("environments") or [] if isinstance(one, dict)), key=lambda one: one.get("rank") or 0)
    if args.step and not args.stage:
        raise m.Stop("--step needs --stage: a step is counted inside one stage. The stages: " + ", ".join(str(env.get("name")) for env in envs))
    groups: dict = {}
    if args.snapshot or args.since:
        if args.stage or args.snapshot and args.since:
            raise m.Stop("--snapshot and --since read the whole definition: without --stage, and one of the two")
        now = snapshot(ado, found, envs, groups)
        if args.since:
            try:
                old = json.loads(Path(args.since).read_text(encoding="utf-8"))
                assert isinstance(old, dict) and isinstance(old.get("stages"), dict)
            except (OSError, ValueError, AssertionError):
                raise m.Stop(f"--since {args.since}: not a snapshot. Make one with: ado release-steps {found.get('id')} --snapshot --out FILE") from None
            if str(old.get("definition")) != str(now["definition"]):
                raise m.Stop(f"--since {args.since} is the snapshot of release definition {old.get('definition')} ({old.get('name')}), not of {now['definition']}")
            try:
                said = since_text(old, now)
            except (AttributeError, TypeError, KeyError):
                raise m.Stop(f"--since {args.since}: not a snapshot this command wrote. Make one with: ado release-steps {found.get('id')} --snapshot --out FILE") from None
            text = json.dumps({"since_revision": old.get("revision"), "revision": now["revision"], "changes": [line.strip() for line in said.splitlines()[2:]]}, indent=2) if args.json else said
        else:
            text = json.dumps(now, indent=2)
    elif args.stage:
        env = next((one for one in envs if str(one.get("name", "")).lower() == args.stage.lower()), None)
        if env is None:
            raise m.Stop(f"release definition {found.get('id')} has no stage {args.stage}; its stages: " + (", ".join(str(one.get("name")) for one in envs) or "none"))
        jobs = jobs_of(ado, env, groups)
        if args.json:
            text = json.dumps(find_step(jobs, args) if args.step else [{"job": name, "steps": rows} for name, rows in jobs], indent=2, default=str)
        else:
            text = step_text(found, env, find_step(jobs, args)) if args.step else files_text(found, env, jobs) if args.files else stage_text(found, env, jobs, args)
    else:
        text = json.dumps(names_only(found), indent=2) if args.json else overview(ado, found, envs, groups)
    if args.out:
        return write_out(args.out, text)
    return text
