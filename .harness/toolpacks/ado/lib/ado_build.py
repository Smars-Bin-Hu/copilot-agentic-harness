"""Build pipelines, read and checked for a change (smars-beta).

  ado pipeline <id> --steps [--job J] [--inputs]   the steps of a classic build pipeline, numbered per job (`#N`, as `step-set --build` counts them)
  ado pipeline <id> --step '#N' [--job J]          one step whole, every input uncut
  ado yaml-check <id> --file F [--branch B] [--param K=V] [--out FILE]
                                                   Azure DevOps checks a changed YAML file and expands its templates; no run is made and nothing is kept there
  ado yaml-check <id> --branch B                   the pipeline as it is on a pushed branch, its templates too, against the default branch

`yaml-check` is Pipelines - Preview (`POST pipelines/{id}/preview`) with `previewRun: true` always: "If true, don't actually create a new run". It sends the text of the one file
given (`yamlOverride`), so only the pipeline's own YAML file is taken. Azure DevOps reads every template that file names from the branch on the server, not from this computer.

The steps of a classic build are changed by lib/ado_steps.py (`step-add`, `step-set`, `step-move`, `step-remove`, each with --build).
This file lives in `lib/`, not in `bin/`: every file of `bin/` is a program on the agent's PATH. `bin/ado` loads it and hands itself over (`bind`).
"""

import difflib
import json
import re
import types
from pathlib import Path

import ado_defview
import ado_steps

SHOWN = 150  # lines of difference printed before --out is named

m = None  # the ado program (bin/ado), set by bind()


def bind(names: dict) -> None:
    global m
    m = types.SimpleNamespace(**names)


def register(add, pipeline) -> None:
    """`pipeline` is the parser of `ado pipeline`: it gets the options that read the steps of a classic build."""
    pipeline.add_argument("--steps", action="store_true", help="the steps of a classic build pipeline, numbered per job")
    pipeline.add_argument("--inputs", action="store_true", help="with --steps: each step's inputs, cut at 160 characters")
    pipeline.add_argument("--step", default=None, help="one step of a classic build pipeline whole, by its name or #N")
    pipeline.add_argument("--job", default=None, help="with --steps or --step: this job only (its name, or its number)")
    one = add("yaml-check", "let Azure DevOps check a changed YAML pipeline file and show what it expands to against the one on the server; no run is made", "id")
    one.add_argument("--file", default="", help="the pipeline's YAML file as you changed it (its own file, not a template); without it, what is on --branch is checked against the default branch")
    one.add_argument("--branch", default="", help="the branch on the server whose templates are used and that it is compared with (the default branch when left out)")
    one.add_argument("--param", action="append", default=[], metavar="K=V", help="a runtime parameter, more than once")
    one.add_argument("--out", default=None, metavar="FILE", help="write the whole expanded YAML into this file")


# --- the steps of a classic build -------------------------------------------------------------------------------------------------------------------------

def build_steps(ado, args) -> str:
    found = ado_steps.classic_build(ado, args.id)
    groups: dict = {}
    jobs = []
    for at, phase in enumerate(found["process"]["phases"], 1):
        name = str(phase.get("name") or f"job {at}")
        if not args.job or args.job.lower() == name.lower() or args.job == str(at):
            jobs.append((name, phase, [ado_defview.row_of(ado, step, str(index), name, groups) for index, step in enumerate(phase.get("steps") or [], 1)]))
    if not jobs:
        raise m.Stop(f"pipeline {found.get('name')} has no job {args.job}; its jobs: " + ", ".join(str(phase.get("name")) for phase in found["process"]["phases"]))
    if args.json:
        return json.dumps({"id": found.get("id"), "name": found.get("name"), "revision": found.get("revision"),
                           "jobs": [{"name": name, "steps": [masked(row) for row in rows]} for name, _phase, rows in jobs]}, indent=2, ensure_ascii=False)
    lines = [f"build pipeline {found.get('id')}  {found.get('name')}  revision {found.get('revision')}  (classic)"]
    if args.step:
        row = ado_defview.find_step([(name, rows) for name, _phase, rows in jobs], args)
        return "\n".join([*lines, f"job {row['job']}", *row_whole(row)])
    for name, phase, rows in jobs:
        when_text = f"  when {phase['condition']}" if phase.get("condition") not in (None, "", "succeeded()") else ""
        lines.append(f"{name}{when_text}")
        for row in rows:
            lines += ado_defview.step_line(row, "  ", args.inputs)
        if not rows:
            lines.append("  -")
    lines.append(f"one step whole: ado pipeline {found.get('id')} --step '#N'" + (" --job \"<job>\"" if len(jobs) > 1 else ""))
    return "\n".join(lines)


def masked(row: dict) -> dict:
    return {**row, "inputs": {key: ado_defview.shown(key, value) for key, value in row["inputs"].items()}, "inside": [masked(inner) for inner in row["inside"]]}


def row_whole(row: dict) -> list:
    return ado_defview.step_text({}, {}, masked(row)).split("\n")[1:]  # its first line names a release definition


# --- a YAML file checked ----------------------------------------------------------------------------------------------------------------------------------

def templates_of(text: str) -> list:
    """The templates a YAML file names on a line of their own (`- template: x.yml`, or under `extends:`); a name may hold an expression."""
    names = [found.group(1).strip().strip("'\"") for found in re.finditer(r"^\s*(?:-\s+)?template\s*:\s*(\S.*?)\s*(?:\s#.*)?$", text, re.MULTILINE)]
    return list(dict.fromkeys(names))


def yaml_check(ado, args) -> str:
    found = ado_steps.build_definition(ado, args.id)
    process, repo = found.get("process") or {}, found.get("repository") or {}
    name = str(process.get("yamlFilename") or "").replace("\\", "/").lstrip("/")
    if not name:
        raise m.Stop(f"pipeline {found.get('id')} ({found.get('name')}) is not a YAML pipeline: its steps are in Azure DevOps (`ado pipeline {found.get('id')} --steps`)")
    main = repo.get("defaultBranch") or "refs/heads/main"
    ref = m.branch_ref(args.branch) or main
    if not args.file and ref == main:
        raise m.Stop("say what to check: --file <the changed file>, or --branch <a pushed branch> to check what is on it")
    path = Path(args.file) if args.file else None
    if path and not path.is_file():
        raise m.Stop(f"--file {args.file}: no such file")
    if path and not path.resolve().as_posix().lower().endswith("/" + name.lower()):
        raise m.Stop(f"--file {args.file} is not the YAML file of pipeline {found.get('name')}: that is {name} of the repository {repo.get('name') or '?'}. "
                     "A template is not checked by itself: it is read from the branch on the server when the pipeline's own file is checked")
    try:
        text = path.read_text(encoding="utf-8-sig") if path else None
    except UnicodeDecodeError:
        raise m.Stop(f"--file {args.file} is not UTF-8 text: save it as UTF-8, as it is in the repository") from None
    given = m.pairs(args.param, "--param")

    def expand(override, ref: str) -> str:
        body = {"previewRun": True, "resources": {"repositories": {"self": {"refName": ref}}}, **({"templateParameters": given} if given else {}), **({"yamlOverride": override} if override is not None else {})}
        return str(ado.call("POST", ado.api + f"pipelines/{found.get('id')}/preview", {"api-version": m.API}, body).get("finalYaml") or "")

    branch = ref.replace("refs/heads/", "")
    base = branch if path else main.replace("refs/heads/", "")  # what it is compared with
    try:
        new = expand(text, ref)
    except m.Stop as error:
        raise m.Stop(f"not checked, or not valid: {error}\nno run was made; the file is {name} of pipeline {found.get('id')} ({found.get('name')}), its templates are read from {branch}") from None
    if not new:
        raise m.Stop("Azure DevOps gave no expanded YAML back: the file is not checked")
    lines = [f"valid: Azure DevOps expands {name}" + ("" if path else f" as it is on {branch}") + f" of pipeline {found.get('id')} ({found.get('name')}) to {len(new.splitlines())} lines; no run was made"]
    templates = templates_of(text) if text else []
    if templates:
        lines.append(f"templates read from the server, not from this computer ({branch}; one with @ from its own repository): {', '.join(templates)}. A change in one of them is not checked here until it is on a branch there")
    try:
        old, why = expand(None, m.branch_ref(base)), ""
    except m.Stop as error:
        old, why = "", str(error)
    if not old:
        lines.append(f"not compared with {base}: the file there does not expand" + (f" ({why})" if why else ""))
    else:
        diff = list(difflib.unified_diff(old.splitlines(), new.splitlines(), f"{base} now", "with your file" if path else branch, lineterm="", n=2))
        lines.append(f"what it changes against {base}, expanded:" if diff else f"expanded, it is the same as {base}: nothing in what Azure DevOps expands has changed")
        lines += diff[:SHOWN]
        if path and any(line.startswith("-") for line in diff[2:]):
            lines.append(f"(lines with - are on {base} and not in your file. Only if one of them is not a line you took out or changed: your copy is older than {base}, take the newest one first)")
        if diff and not path:
            lines.append(f"When the change on {branch} is in a template, every other pipeline that uses the template changes too: check each of them the same way, `ado yaml-check <pipeline> --branch {branch}`")
        if len(diff) > SHOWN:
            lines.append(f"... {len(diff) - SHOWN} more lines of difference: --out FILE writes the whole expanded YAML")
    if args.out:
        lines.append(ado_defview.write_out(args.out, new))
    return "\n".join(lines)
