"""A release definition as the files of `cicd/` in a knowledge base (smars-beta): `ado release-skeleton`.

  ado release-skeleton <definition> --out <task>/DEV/<knowledge base>/cicd

writes what the definition says, so that nobody copies it by hand: `<pipeline>/pipeline.json` (artifacts, stages, how each stage differs, variable names),
`<pipeline>/steps.jsonl` (one line per step, with the files it names), `_snapshots/<pipeline>.json`, an empty `<pipeline>/pipeline.md`, and the lines of the pipeline in
`index.jsonl` and `shared.jsonl`. What a step does, changes, and whether it may run twice is left to the reader; `harness kb check` names what is open.

Run again after the definition changed, it keeps what was written: a step that is the same keeps its line; a step that changed keeps its text and gets `check`, which
`harness kb check` reports until somebody read the step again. No value of a variable and no input is written, only names of files, and names of servers that a system of the
knowledge base registers (`servers` of a stage). The form: `.harness/contracts/kb/cicd.md`.

This file lives in `lib/`, not in `bin/`. `bin/ado` loads it and hands itself over (`bind`).
"""

import difflib
import json
import re
import sys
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
    for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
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
        found = json.loads(path.read_text(encoding="utf-8-sig"))
        assert isinstance(found, dict)
    except (ValueError, AssertionError):
        raise m.Stop(f"{path}: not a JSON object. Correct it first: this command would lose it") from None
    return found


def jsonl(rows: list) -> str:
    return "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)


# --- the definition -----------------------------------------------------------------------------------------------------------------------------------------

def source_of(art: dict) -> tuple:
    """("repo" | "built_by" | "source", name) of an artifact: files straight from a repository, what a build made, or anything else (a package feed, a container registry)."""
    kind, name = str(art.get("type")).lower(), ado_defview.source_name(art)
    if kind in ("build", "jenkins", "pipeline"):
        return "built_by", name
    return ("repo", name.rsplit("/", 1)[-1]) if kind in ("git", "github", "githubrelease", "bitbucket") else ("source", name)


def artifacts_of(found: dict, old: dict, sources: dict) -> tuple:
    """(the artifacts for pipeline.json, {repository a path was written with: the one it is now}). What was written by hand stays as long as the definition names the same source as when it
    was read (`sources`, kept in the snapshot)."""
    was = {str(one.get("alias")): one for one in old.get("artifacts") or [] if isinstance(one, dict)}
    now = {str(art.get("alias") or "") for art in found.get("artifacts") or []}
    free = [one for alias, one in was.items() if alias not in now]  # their alias is gone: another alias of the same source is the same artifact
    out, moved = [], {}
    for art in found.get("artifacts") or []:
        branch = ((art.get("definitionReference") or {}).get("defaultVersionBranch") or (art.get("definitionReference") or {}).get("branches") or {}).get("name") or ""
        (key, source), raw = source_of(art), ado_defview.source_name(art)

        def same(one: dict) -> bool:  # the same source as when it was read; a snapshot of before has none
            return sources[str(one.get("alias"))] == raw if str(one.get("alias")) in sources else one.get(key) == source

        row = {"alias": str(art.get("alias") or ""), **({key: source} if source else {}), **({"branch": branch} if branch else {})}
        before = was.get(row["alias"]) or next((one for one in free if source and same(one)), {})
        if before and same(before):
            row.update({name: before[name] for name in ("repo", "packs", "level", "evidence", "check") if name in before and (name != "repo" or key == "repo")})
        elif before:
            if before.get("repo"):
                moved[str(before["repo"])] = source
            if before.get("packs"):
                row.update({name: before[name] for name in ("packs", "level", "evidence") if name in before})
                row["check"] = f"it was from {sources.get(str(before.get('alias'))) or before.get('built_by') or before.get('repo') or before.get('source')}"
        out.append(row)
    return out, moved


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
    if not any(not name.lower().endswith(RUNS) for name in names):
        line["deploys"] = "unknown"  # an inline script, a task that names no file: the reader says what it brings, or takes the field out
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


def kept(steps: list, old_rows: list, old_marks: dict, moved: dict, revision) -> tuple:
    """(the lines, how many are new, how many must be read again, the old lines that belong to no step any more).

    What was written into a step goes with the step: by its stage, job and name; else by its mark (the same step in a stage or a job with another name); else by its name in its
    stage; else by its number there (another name); else by its name in any stage. Not the same mark as before: the line says so in `check`."""
    def mark_of(row: dict) -> str:
        return old_marks.get((row.get("stage"), row.get("job"), row.get("step"), str(row.get("n")))) or ""

    def place(row: dict) -> tuple:
        return row.get("stage"), row.get("job"), row.get("step")

    left, found = list(old_rows), {}
    tests = (lambda row, line, mark: place(row) == place(line) and mark_of(row) == mark,
             lambda row, line, mark: place(row) == place(line) and row.get("n") == line["n"],
             lambda row, line, mark: place(row) == place(line),
             lambda row, line, mark: mark_of(row) == mark,
             lambda row, line, mark: row.get("stage") == line["stage"] and row.get("step") == line["step"],
             lambda row, line, mark: (row.get("stage"), row.get("job"), row.get("n")) == (line["stage"], line.get("job"), line["n"]),
             lambda row, line, mark: row.get("step") == line["step"])
    for test in tests:
        for at, (line, mark) in enumerate(steps):
            before = next((row for row in left if test(row, line, mark)), None) if at not in found else None
            if before is not None:
                found[at] = before
                left = [row for row in left if row is not before]
    def likes(rows: list, mark: str) -> list:
        return [row for row in rows if mark_of(row) == mark]

    out, fresh, again = [], 0, 0
    for at, (line, mark) in enumerate(steps):
        before = found.get(at)
        if before is None:
            fresh += 1
            out.append(line)
            continue
        hand = {key: before[key] for key in HAND if key in before} if written(before) or mark_of(before) == mark else {}  # not read yet and changed: the definition's paths, not the old ones
        if hand and not line.get("off"):
            old = [name for key in ("runs", "deploys") for path in (before.get(key) if isinstance(before.get(key), list) else []) for name in [str(path).partition("/")[0]] if name in moved]
            named = line.get("runs", []) + [name for name in line.get("deploys", []) if isinstance(line["deploys"], list)]
            why = [f"it was called {before.get('step')}"] if before.get("step") != line["step"] else []
            why += [f"the artifact from {old[0]} is from {moved[old[0]] or 'another source'} now"] if old else []
            alike = likes(old_rows, mark)
            if len({json.dumps([row.get(key) for key in HAND]) for row in alike}) > 1 and len(alike) > sum(1 for _line, one in steps if one == mark):
                why.append("several steps were just like it, and one is gone: is this its text")
            if written(before) and (mark_of(before) != mark or why):
                hand["check"] = f"changed by revision {revision}" + "".join("; " + one for one in why) + (f"; it names {', '.join(named)} now" if named else "")
            elif before.get("check"):
                hand["check"] = before["check"]
            again += "check" in hand
            line = {key: value for key, value in line.items() if key not in ("runs", "deploys")}  # somebody read this step: its paths are theirs, also the ones taken out
        both = {**line, **hand}
        out.append({key: both[key] for key in sorted(both, key=lambda key: ORDER.index(key) if key in ORDER else len(ORDER))})
    return out, fresh, again, left


def written(row: dict) -> bool:
    """Did somebody write into this line? The paths alone may be the program's."""
    return any(row.get(key) for key in HAND if key not in ("runs", "deploys"))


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


# --- the server of a stage ------------------------------------------------------------------------------------------------------------------------------------

def plain(holder: dict) -> dict:
    """The variables that are not secret, as text."""
    return {str(key): str((value or {}).get("value") or "") for key, value in (holder.get("variables") or {}).items() if not (value or {}).get("isSecret")}


def group_values(ado, ids: list) -> dict:
    """{id: (name, variables)} of variable groups; {} when they cannot be read: the server is then found elsewhere or asked for."""
    if not ids:
        return {}
    try:
        rows = ado.call("GET", ado.api + "distributedtask/variablegroups", {"groupIds": ",".join(ids), "api-version": m.API}).get("value") or []
    except m.Stop:
        return {}
    return {str(row.get("id")): (str(row.get("name") or row.get("id")), plain(row)) for row in rows if isinstance(row, dict)}


def inputs_of(rows: list) -> list:
    """[(where, text)] of the inputs of the steps that are on, those inside a task group too."""
    out = []
    for row in rows:
        if row["on"]:
            out += [(f"input {key} of step #{row['n']} {row['name']}", str(value)) for key, value in row["inputs"].items()] + inputs_of(row["inside"])
    return out


def named(places, texts: list) -> dict:
    """{a registered server: where it is named}."""
    found: dict = {}
    for source, text in texts:
        for server in places.named_in(text):
            found.setdefault(server, []).append(source)
    return found


def servers_named(ado, places, found: dict, envs: list, groups: dict) -> list:
    """[({server: [where the stage names it]}, may it be written)] per stage: what the stage's own variables and variable groups name; else what the inputs of its steps name; else what the
    definition's variables name, which are the same for every stage and so say nothing of one (unless it is the only one)."""
    ids = list(dict.fromkeys(str(one) for holder in [found, *envs] for one in holder.get("variableGroups") or []))
    values = group_values(ado, ids)

    def of(holder: dict) -> list:
        return [(f"variable {key}", text) for key, text in plain(holder).items()] + [
            (f"variable {key} of the group {values[str(one)][0]}", text) for one in holder.get("variableGroups") or [] if str(one) in values for key, text in values[str(one)][1].items()]

    out = []
    for env in envs:
        mine = {str(key).lower() for key in env.get("variables") or {}}
        wide = [(source, text) for source, text in of(found) if source.partition(" ")[2].partition(" ")[0].lower() not in mine]
        own = named(places, of(env)) or named(places, inputs_of(ado_defview.flat(ado_defview.jobs_of(ado, env, groups))))
        out.append((own, True) if own else (named(places, wide), len(envs) == 1))
    return out


def with_servers(stages: list, envs: list, seen: list, old: dict, shot: dict, revision) -> tuple:
    """(the stages with `servers`, a text per stage that has one, a text per stage that has none). One server named: it is written. Several: the reader chooses, a source is no target.
    What stands there stays; when the definition names other servers than when it was written, the stage gets `servers_check`."""
    before = {str(one.get("name")): one for one in old.get("stages") or [] if isinstance(one, dict)}
    taken = {name: one for name, one in (shot.get("stages") or {}).items() if isinstance(one, dict)}
    by_id = {one["id"]: name for name, one in taken.items() if one.get("id") is not None}
    out, known, left = [], [], []
    for stage, env, (found, sure) in zip(stages, envs, seen):
        was = by_id.get(env.get("id"), "" if by_id else stage["name"])  # a stage goes by its id: after a move two stages may have swapped their names
        has = {key: before.get(was, {})[key] for key in ("servers", "servers_from", "servers_check") if key in before.get(was, {})}
        told = "; ".join(f"{server} ({', '.join(sources[:2])})" for server, sources in found.items())
        if not has.get("servers") and has.get("servers") != [] and len(found) == 1 and sure:
            server, sources = next(iter(found.items()))
            has = {"servers": [server], "servers_from": sources[0]}
        elif has.get("servers") and sorted(found) != taken.get(was, {}).get("servers") and not set(has["servers"]) <= set(found) and (found or taken.get(was, {}).get("servers")):
            has["servers_check"] = f"revision {revision} names " + (told or "no registered server any more")
        if "servers" in has:
            known.append(f"{stage['name']}: {', '.join(map(str, has['servers'] or [])) or 'none'}" + (f" ({has['servers_from']})" if has.get("servers_from") else "") + (", TO CHECK" if "servers_check" in has else ""))
        else:
            left.append(f"{stage['name']}" + (f": its settings name {told}" if told else ""))
        first = {key: stage[key] for key in ("name", "starts", "approval") if key in stage}
        out.append({**first, **has, **stage})
    return out, known, left


def approved(name: str) -> None:
    """DEV/ of a task is written only after its plan is approved. The gate holds the agent's own edits to that; this program writes there as a read, so it asks the same question itself."""
    root = m.harness_root()
    sys.path.insert(0, str(root / ".harness" / "engine"))
    from core import tasks  # noqa: PLC0415 - the harness's own reading of the approval

    task = f"{tasks.TASKS_DIR}/{name}"
    if not tasks.plan_approved(root, task):
        raise m.Stop(f"the plan of the task {name} is not approved (or it changed since), and DEV/ is written only after that: nothing was written. Write {task}/PLAN.md and let the user approve it. Until then `ado release-steps <definition>` shows what there is to learn")


def release_skeleton(ado, args) -> str:
    found = ado.call("GET", ado.rm + f"release/definitions/{m.release_definition(ado, args.id)}", {"api-version": m.API})
    out = Path(args.out)
    try:
        inside = out.resolve().relative_to(Path.cwd().resolve()).parts
    except ValueError:
        inside = ()
    if out.resolve().name != "cicd" or inside[:3] != (".workspace", "sandbox", "tasks") or len(inside) < 6 or inside[4] != "DEV":
        raise m.Stop(f"--out {args.out}: the cicd folder in the DEV/ of a task (.workspace/sandbox/tasks/<task>/DEV/<knowledge base>/cicd)")
    approved(inside[3])
    envs = sorted((one for one in found.get("environments") or [] if isinstance(one, dict)), key=lambda one: one.get("rank") or 0)
    if not envs:
        raise m.Stop(f"release definition {found.get('id')} has no stage: nothing to write")
    name = re.sub(r"[^\w.-]+", "-", str(found.get("name"))).strip("-._") or f"definition-{found.get('id')}"
    index, shared = records(out / "index.jsonl"), records(out / "shared.jsonl")
    before = next((row for row in index if str(row.get("definition")) == str(found.get("id")) and row.get("pipeline")), {})
    if before:
        name = str(before["pipeline"])  # the folder keeps its name when the definition gets another
    elif name.lower() in {"index.jsonl", "shared.jsonl", *(str(row.get("pipeline")).lower() for row in index)}:
        name = f"{name}-{found.get('id')}"  # two definitions of one name, or of names that are one folder on Windows and macOS
    if name != re.sub(r"[^\w.-]+", "-", name) or name.startswith((".", "_")):
        raise m.Stop(f"{out}/index.jsonl: `{name}` is no name of a folder. Correct it first")
    folder = out / name
    old, old_rows, shot = facts(folder / "pipeline.json"), records(folder / "steps.jsonl"), facts(out / "_snapshots" / f"{name}.json")
    groups: dict = {}
    artifacts, moved = artifacts_of(found, old, shot.get("artifacts") or {})
    stages, steps = read(ado, found, envs, groups, {one["alias"].lower(): one for one in artifacts})
    from core import kbstages  # noqa: PLC0415 - `approved` made the engine reachable

    registered = kbstages.Places(m.harness_root(), out.resolve().parent / "systems")
    seen = servers_named(ado, registered, found, envs, groups)
    stages, known, left = with_servers(stages, envs, seen, old, shot, found.get("revision"))
    lines, fresh, again, gone = kept(steps, old_rows, marks_of(shot, old_rows), moved, found.get("revision"))
    ids = list(dict.fromkeys(str(one) for holder in [found, *envs] for one in holder.get("variableGroups") or []))
    if any(one == "?" for one in names_of(m.group_names(ado, ids))):
        raise m.Stop(f"the names of the variable groups {', '.join(ids)} cannot be read (a missing right, or a group that is gone): nothing was written. Ask for the right to read the library, then run it again")
    uses = [f"taskgroup:{group.get('name') or key}" for key, group in groups.items()] + [f"vargroup:{one}" for one in names_of(m.group_names(ado, ids))]
    variables = [(key, bool((value or {}).get("isSecret"))) for holder in [found, *envs] for key, value in (holder.get("variables") or {}).items()]
    card = {"name": found.get("name"), "definition": found.get("id"), "revision": found.get("revision"), "artifacts": artifacts, "stages": stages, "uses": uses,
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
    taken = ado_defview.snapshot(ado, found, envs, groups)
    for env, (servers, _sure) in zip(envs, seen):
        taken["stages"][str(env.get("name"))].update(id=env.get("id"), servers=sorted(servers))
    files = {f"{name}/pipeline.json": json.dumps(card, indent=2, ensure_ascii=False) + "\n", f"{name}/steps.jsonl": jsonl(lines),
             f"_snapshots/{name}.json": json.dumps({"note": f"For the programs only. To read about this pipeline: harness kb cicd {name}", **taken}, separators=(",", ":"), ensure_ascii=False) + "\n"}
    if not (folder / "pipeline.md").is_file():
        files[f"{name}/pipeline.md"] = CARD.format(name=name)
    files["index.jsonl"] = jsonl(sorted([item for item in index if item is not before] + [row], key=lambda item: str(item.get("pipeline"))))
    files["shared.jsonl"] = jsonl(sorted([one for one in shared if one.get("used_by")], key=lambda item: str(item.get("id"))))
    places = {}
    for file in files:  # all are looked at before the first is written: a refusal leaves everything as it was
        if out.resolve() not in (out / file).resolve().parents:
            raise m.Stop(f"{out / file} is a link out of {args.out}: nothing was written")
        places[file] = ado_defview.place(str(out / file))
    for file, text in files.items():
        places[file].write_text(text, encoding="utf-8")
    off = sum(1 for line in lines if line.get("off"))
    lost = [row for row in gone if written(row)]
    return "\n".join([f"release definition {found.get('id')}  {found.get('name')}  revision {found.get('revision')} -> {args.out}/{name}",
                      f"{len(stages)} stages; {len(lines)} step lines ({off} off): {fresh} new, {len(lines) - fresh - again} kept, {again} to read again, {len(gone)} gone",
                      *([f"these steps are no more in the definition; what was written about them is taken out of steps.jsonl. Use what still holds:", *("  " + json.dumps(row, ensure_ascii=False) for row in lost)] if lost else []),
                      *([f"the server each stage deploys to: {'; '.join(known)}"] if known else []),
                      *([f"server not known: {'; '.join(left)}. " + ("Look which one the stage deploys to, or ask the user; then write `servers` (`[]` for none) and `servers_from` into the stage in pipeline.json"
                         if registered.found else "No system is registered in the knowledge base: learn the system first (skill generic-kb-system-learn), then run this again")] if left else []),
                      f"left to write: per step `does`, `deploys` where it says unknown (take the field out when the step brings nothing), `changes`, `rerun`, `why`, `level`, `evidence`; which folders each artifact is built from (`packs`); `what` in index.jsonl and shared.jsonl; {name}/pipeline.md",
                      f"then: harness kb check --path {args.out}"])
