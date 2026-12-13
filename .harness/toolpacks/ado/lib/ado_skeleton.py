"""A release definition as the files of `cicd/` in a knowledge base (smars-beta): `ado release-skeleton`.

  ado release-skeleton <definition> --out <task>/DEV/<knowledge base>/cicd

writes what the definition says, so that nobody copies it by hand: `<pipeline>/pipeline.json` (artifacts, stages, how each stage differs, variable names),
`<pipeline>/steps.jsonl` (one line per step, with the files it names), `_snapshots/<pipeline>.json`, an empty `<pipeline>/pipeline.md`, and the lines of the pipeline in
`index.jsonl` and `shared.jsonl`. What a step does, changes, and whether it may run twice is left to the reader; `harness kb check` names what is open.

Run again after the definition changed, it keeps what was written: a step that is the same keeps its line; a step that changed keeps its text and gets `check`, which
`harness kb check` reports until somebody read the step again. No value of a variable and no input is written, only names of files. The form: `.harness/contracts/kb/cicd.md`.

This file lives in `lib/`, not in `bin/`. `bin/ado` loads it and hands itself over (`bind`).
"""

import difflib
import json
import re
import types
from pathlib import Path

import ado_defview

m = None  # the ado program (bin/ado), set by bind()
RUNS = (".py", ".ps1", ".psm1", ".sh", ".cmd", ".bat")  # a script the step runs; any other file it names is taken as what it deploys
HAND = ("does", "runs", "deploys", "picks", "changes", "rerun", "why", "level", "evidence", "more")  # what a person or an agent writes into a step
ORDER = ("stage", "job", "n", "step", "off", "check", "group", "when", "goes_on_after_an_error", "does", "runs", "deploys", "picks", "changes", "rerun", "why", "level", "evidence", "more")  # the fields of a line, as written
ROOT = re.compile(r"^\$\((?:System\.DefaultWorkingDirectory|System\.ArtifactsDirectory|Agent\.ReleaseDirectory)\)/", re.IGNORECASE)
CARD = """# {name}

<What it deploys and how, in a few sentences.>

Stages and steps: `harness kb cicd {name}`. One step, with what it deploys: add `--step N`.

## When you change something

## Traps

## Not known
"""


def bind(names: dict) -> None:
    global m
    m = types.SimpleNamespace(**names)


def register(add) -> None:
    one = add("release-skeleton", "a release definition as the files of a knowledge base's cicd/ folder: the facts by program, what explains is left to write; run again, it keeps what was written", "id")
    one.add_argument("--out", required=True, metavar="FOLDER", help="the cicd folder in a task's DEV/ (its name must be cicd)")


# --- files --------------------------------------------------------------------------------------------------------------------------------------------------

def records(path: Path) -> list:
    """The records of a JSONL file that is there. A line that cannot be read stops the command: writing the file again would lose it."""
    if not path.is_file():
        return []
    rows = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if line.strip():
            try:
                row = json.loads(line)
                assert isinstance(row, dict)
            except (ValueError, AssertionError):
                raise m.Stop(f"{path}: line {number} is not one JSON object. Correct it first: this command would lose it") from None
            rows.append(row)
    return rows


def facts(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
        assert isinstance(found, dict)
    except (ValueError, AssertionError):
        raise m.Stop(f"{path}: not a JSON object. Correct it first: this command would lose it") from None
    return found


def jsonl(rows: list) -> str:
    return "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)


# --- the definition -----------------------------------------------------------------------------------------------------------------------------------------

def artifacts_of(found: dict, old: dict) -> list:
    was = {str(one.get("alias")): one for one in old.get("artifacts") or [] if isinstance(one, dict)}
    out = []
    for art in found.get("artifacts") or []:
        ref = art.get("definitionReference") or {}
        branch = (ref.get("defaultVersionBranch") or ref.get("branches") or {}).get("name") or ""
        source = (ref.get("definition") or {}).get("name") or (ref.get("repository") or {}).get("name") or ""
        row = {"alias": str(art.get("alias") or "")}
        row.update({"built_by": source} if str(art.get("type")).lower() in ("build", "jenkins", "pipeline") else {"repo": source} if source else {})
        row.update({"branch": branch} if branch else {})
        before = was.get(row["alias"]) or {}
        same = before.get("built_by", row.get("built_by")) == row.get("built_by")
        out.append({**row, **({key: before[key] for key in ("repo", "packs", "level", "evidence") if key in before} if same else {})})
    return out


def where(name: str, aliases: dict) -> str:
    """A file as a step names it -> `<repository>/<path>` or `<artifact>/<file>`; as written when the step does not say where it is."""
    name = ROOT.sub("", name.replace("\\", "/"))
    first, _, rest = name.partition("/")
    art = aliases.get(first.lower())
    return f"{art.get('repo') or art['alias']}/{rest}" if art and rest else name


def line_of(row: dict, stage: str, many_jobs: bool, aliases: dict) -> dict:
    line = {"stage": stage, **({"job": row["job"]} if many_jobs else {}), "n": row["n"], "step": row["name"]}
    if not row["on"]:
        return {**line, "off": True}
    if row["group"]:
        line["group"] = f"taskgroup:{row['group']}"
    if row["when"] and row["when"] != "succeeded()":
        line["when"] = row["when"]
    if row["keeps_going"]:
        line["goes_on_after_an_error"] = True
    names = [where(name, aliases) for name in ado_defview.files_of(row)]
    for key, rows in (("runs", [name for name in names if name.lower().endswith(RUNS)]), ("deploys", [name for name in names if not name.lower().endswith(RUNS)])):
        if rows:
            line[key] = rows
    return line


def differs(base: list, other: list, many_jobs: bool) -> tuple:
    """([what this stage has different], [its steps that need a line of their own: the base stage has none, has it off, or runs other files])."""
    told, more = [], []

    def say(row: dict, word: str, what: str = "", of: str = "") -> None:
        told.append({**({"job": row["job"]} if many_jobs else {}), "n": row["n"], **({"of": of} if of and of != row["n"] else {}), "step": row["name"], "is": word, **({"what": what} if what else {})})

    keys = [[ado_defview.same_key(row) for row in rows] for rows in (base, other)]
    for tag, a0, a1, b0, b1 in difflib.SequenceMatcher(None, keys[0], keys[1], autojunk=False).get_opcodes():
        if tag != "equal":
            for row in base[a0:a1]:
                say(row, "gone")
            for row in other[b0:b1]:
                say(row, "added")
                more.append(row)
            continue
        for old, new in zip(base[a0:a1], other[b0:b1]):
            if old["on"] != new["on"]:
                say(new, "on" if new["on"] else "off", of=old["n"])
                more += [new] if new["on"] else []
            elif ado_defview.whole_key(old) != ado_defview.whole_key(new):
                inputs = sorted(key for key in set(old["inputs"]) | set(new["inputs"]) if old["inputs"].get(key) != new["inputs"].get(key))
                say(new, "changed", "inputs " + ", ".join(inputs) if inputs else "its condition, its settings or the steps of its task group", of=old["n"])
                more += [new] if new["on"] and ado_defview.files_of(old) != ado_defview.files_of(new) else []
    return told, more


def read(ado, found: dict, envs: list, groups: dict, aliases: dict) -> tuple:
    """(the stages for pipeline.json, [(line of steps.jsonl, mark)])."""
    stages, steps, seen = [], [], []
    for env in envs:
        jobs = ado_defview.jobs_of(ado, env, groups)
        rows, many = ado_defview.flat(jobs), len(jobs) > 1
        approval = m.approvers(env.get("preDeployApprovals"))
        stage = {"name": str(env.get("name")), "starts": ado_defview.starts(env), **({"approval": approval} if approval != "automatic" else {})}
        best = max((one for one in seen if one[3]), key=lambda one: ado_defview.likeness(one[1], rows), default=None) if rows else None
        equal = next((one[0] for one in seen if rows and one[2] == many and [ado_defview.whole_key(row) for row in one[1]] == [ado_defview.whole_key(row) for row in rows]), None)
        take = rows
        if equal:
            stage["steps"], take = f"same as {equal}", []
        elif best and best[2] == many and ado_defview.likeness(best[1], rows) >= ado_defview.NEAR:
            told, take = differs(best[1], rows, many)
            stage.update(steps=f"as {best[0]}", differs=told)
            seen.append((stage["name"], rows, many, False))
        else:
            stage["steps"] = "own"
            seen.append((stage["name"], rows, many, True))
        stages.append(stage)
        steps += [(line_of(row, stage["name"], many, aliases), ado_defview.mark(row)) for row in take]
    return stages, steps


def kept(steps: list, old_rows: list, old_marks: dict, revision) -> tuple:
    """(the lines, how many are new, how many must be read again): what was written into a step before goes with it, by its name; a step that changed says so."""
    left = list(old_rows)
    out, fresh, again = [], 0, 0
    for line, mark in steps:
        same = [row for row in left if (row.get("stage"), row.get("job"), row.get("step")) == (line["stage"], line.get("job"), line["step"])]
        before = next((row for row in same if row.get("n") == line["n"]), same[0] if same else None)
        if before is None:
            fresh += 1
            out.append(line)
            continue
        left.remove(before)
        changed = old_marks.get((before.get("stage"), before.get("job"), before.get("step"), str(before.get("n")))) != mark or bool(before.get("off")) != bool(line.get("off"))
        hand = {} if line.get("off") else {key: before[key] for key in HAND if key in before}
        if changed and hand and not before.get("off"):
            again += 1
            named = line.get("runs", []) + line.get("deploys", [])
            hand["check"] = f"changed by revision {revision}" + (f"; it names {', '.join(named)} now" if named else "")
        elif before.get("check") and hand:
            again += 1
            hand["check"] = before["check"]
        if before.get("does") and hand:  # somebody read this step: its paths are theirs, also the ones taken out
            line = {key: value for key, value in line.items() if key not in ("runs", "deploys")}
        both = {**line, **hand}
        out.append({key: both[key] for key in sorted(both, key=lambda key: ORDER.index(key) if key in ORDER else len(ORDER))})
    return out, fresh, again


def marks_of(shot: dict, rows: list) -> dict:
    """{(stage, job as the line has it, step, n): mark} of the snapshot kept beside the lines."""
    jobs = {}
    for name, stage in (shot.get("stages") or {}).items():
        for one in stage.get("steps") or []:
            jobs[(name, one.get("job"), one.get("name"), str(one.get("n")))] = one.get("mark")
            jobs.setdefault((name, None, one.get("name"), str(one.get("n"))), one.get("mark"))
    return jobs


def names_of(text: str) -> list:
    """`orders-common (31), x (32)` -> the names."""
    return [name for name in re.split(r" \(\d+\)(?:, |$)", text) if name and name != "-"]


def release_skeleton(ado, args) -> str:
    found = ado.call("GET", ado.rm + f"release/definitions/{m.release_definition(ado, args.id)}", {"api-version": m.API})
    out = Path(args.out)
    try:
        inside = out.resolve().relative_to(Path.cwd().resolve()).parts
    except ValueError:
        inside = ()
    if out.resolve().name != "cicd" or inside[:1] != (".workspace",) or "DEV" not in inside:
        raise m.Stop(f"--out {args.out}: the cicd folder in the DEV/ of a task (.workspace/sandbox/tasks/<task>/DEV/<knowledge base>/cicd)")
    envs = sorted((one for one in found.get("environments") or [] if isinstance(one, dict)), key=lambda one: one.get("rank") or 0)
    if not envs:
        raise m.Stop(f"release definition {found.get('id')} has no stage: nothing to write")
    name = re.sub(r"[^\w.-]+", "-", str(found.get("name"))).strip("-._") or f"definition-{found.get('id')}"
    index, shared = records(out / "index.jsonl"), records(out / "shared.jsonl")
    before = next((row for row in index if str(row.get("pipeline")) == name), {})
    if before and str(before.get("definition")) != str(found.get("id")):
        raise m.Stop(f"{out}/{name} is release definition {before.get('definition')}, not {found.get('id')}: two definitions of one name")
    folder = out / name
    old, old_rows, shot = facts(folder / "pipeline.json"), records(folder / "steps.jsonl"), facts(out / "_snapshots" / f"{name}.json")
    groups: dict = {}
    artifacts = artifacts_of(found, old)
    stages, steps = read(ado, found, envs, groups, {one["alias"].lower(): one for one in artifacts})
    lines, fresh, again = kept(steps, old_rows, marks_of(shot, old_rows), found.get("revision"))
    ids = list(dict.fromkeys(str(one) for holder in [found, *envs] for one in holder.get("variableGroups") or []))
    uses = [f"taskgroup:{group.get('name') or key}" for key, group in groups.items()] + [f"vargroup:{one}" for one in names_of(m.group_names(ado, ids))]
    variables = [(key, bool((value or {}).get("isSecret"))) for holder in [found, *envs] for key, value in (holder.get("variables") or {}).items()]
    card = {"definition": found.get("id"), "revision": found.get("revision"), "artifacts": artifacts, "stages": stages, "uses": uses,
            "variables": sorted({key for key, secret in variables if not secret}), "secrets": sorted({key for key, secret in variables if secret})}
    repos = sorted({one["repo"] for one in artifacts if one.get("repo")} | {str(source).partition("/")[0] for one in artifacts for pack in one.get("packs") or [] for source in pack.get("from") or []})
    row = {"pipeline": name, "what": before.get("what", ""), "kind": "classic release", "definition": found.get("id"), "revision": found.get("revision"), "repos": repos,
           "stages": [one["name"] for one in stages], "card": f"{name}/pipeline.md"}
    for ident in uses:
        one = next((item for item in shared if item.get("id") == ident), None)
        if one is None:
            shared.append({"id": ident, "what": "", "used_by": [name]})
        elif name not in (one.get("used_by") or []):
            one["used_by"] = sorted([*(one.get("used_by") or []), name])
    for one in shared:
        if one.get("id") not in uses and name in (one.get("used_by") or []):
            one["used_by"] = [item for item in one["used_by"] if item != name]
    files = {f"{name}/pipeline.json": json.dumps(card, indent=2, ensure_ascii=False) + "\n", f"{name}/steps.jsonl": jsonl(lines),
             f"_snapshots/{name}.json": json.dumps({"note": f"For the programs only. To read about this pipeline: harness kb cicd {name}", **ado_defview.snapshot(ado, found, envs, groups)}, separators=(",", ":"), ensure_ascii=False) + "\n"}
    if not (folder / "pipeline.md").is_file():
        files[f"{name}/pipeline.md"] = CARD.format(name=name)
    for file, text in files.items():
        ado_defview.place(str(out / file)).write_text(text, encoding="utf-8")
    ado_defview.place(str(out / "index.jsonl")).write_text(jsonl(sorted([item for item in index if item is not before] + [row], key=lambda item: str(item.get("pipeline")))), encoding="utf-8")
    ado_defview.place(str(out / "shared.jsonl")).write_text(jsonl(sorted([one for one in shared if one.get("used_by")], key=lambda item: str(item.get("id")))), encoding="utf-8")
    off = sum(1 for line in lines if line.get("off"))
    gone = len(old_rows) - (len(lines) - fresh)
    return "\n".join([f"release definition {found.get('id')}  {found.get('name')}  revision {found.get('revision')} -> {args.out}/{name}",
                      f"{len(stages)} stages; {len(lines)} step lines ({off} off): {fresh} new, {len(lines) - fresh - again} kept, {again} to read again, {gone} gone",
                      f"left to write: per step `does`, `changes`, `rerun`, `why`, `level`; which folders each artifact is built from (`packs`); `what` in index.jsonl and shared.jsonl; {name}/pipeline.md",
                      f"then: harness kb check --path {args.out}"])
