"""The `cicd/` part of the knowledge base (smars-beta): how the code gets to each environment.

  <knowledge base>/cicd/
    index.jsonl              one line per pipeline
    shared.jsonl             one line per task group or variable group
    <pipeline>/
      pipeline.md            what explains: what it is, what to change, traps, not known
      pipeline.json          the facts: artifacts, stages and how they differ, variable names
      steps.jsonl            one line per step of a stage with steps of its own, with the paths it runs and deploys
    _snapshots/<pipeline>.json   for the programs only: the revision and one mark per step, when it was learned. Away from the cards: it is large, and `cat <pipeline>/*` would read it

A pipeline deploys every domain at once, so nothing here names a domain or lists objects. A step names the paths of the repository it deploys; a domain's index names the
path of each object; `harness kb cicd` joins the two when asked. The contract is `.harness/contracts/kb/cicd.md`. Nothing here reaches Azure DevOps.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import domainskills, gitread, kbstages, kbstd, messages, targets

FOLDER = "cicd"
INDEX, SHARED, FACTS, STEPS, SNAPSHOTS, CARD = "index.jsonl", "shared.jsonl", "pipeline.json", "steps.jsonl", "_snapshots", "pipeline.md"
INDEX_REQUIRED = ("pipeline", "what", "kind", "definition", "revision", "stages", "card")
RERUN = ("yes", "no", "unknown")
PICKS = ("changed", "listed", "unknown")
UNKNOWN = "unknown"  # in `deploys`: it brings something, and nobody knows which files
CHANGES = ("added", "gone", "on", "off", "changed")
CARD_LINES = 60
SHOWN = 20  # objects or files an answer lists before it only counts


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, **values)


# --- reading ----------------------------------------------------------------------------------------


def read_json(path: Path) -> Dict[str, Any]:
    try:
        found = json.loads(path.read_text(encoding="utf-8-sig"))  # an editor on Windows may put a mark in front
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def read_lines(path: Path) -> Tuple[List[Dict[str, Any]], List[str]]:
    """(the records, the lines that are not one JSON object each)."""
    rows, bad = [], []
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, ValueError):
        return [], []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError as error:
            row = None
            bad.append(say("kbcicd.bad_line", file=path.name, line=number, error=error))
        else:
            if not isinstance(row, dict):
                bad.append(say("kbcicd.bad_line", file=path.name, line=number, error="not an object"))
                row = None
        if row is not None:
            rows.append(row)
    return rows, bad


def folders(root: Path) -> List[Path]:
    return [base / FOLDER for _name, base in targets.knowledge_bases(root) if (base / FOLDER).is_dir()]


def words(value: Any) -> List[str]:
    """A list of texts, whatever the file holds in its place."""
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else [value] if isinstance(value, str) else []


def dicts(value: Any) -> List[Dict[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


class Pipeline:
    def __init__(self, folder: Path, line: Optional[Dict[str, Any]] = None) -> None:
        self.folder, self.name, self.line = folder, folder.name, line or {}
        self.facts = read_json(folder / FACTS)
        self.steps, self.bad = read_lines(folder / STEPS)
        self.placed: Dict[int, List[str]] = {}

    def stages(self) -> List[Dict[str, Any]]:
        return dicts(self.facts.get("stages"))

    def base_of(self, stage: Dict[str, Any]) -> str:
        """The stage whose steps this one has (its own name when the steps are its own)."""
        steps = str(stage.get("steps") or "own")
        return steps.split(" as ", 1)[1] if steps.startswith("same as ") else steps[3:] if steps.startswith("as ") else str(stage.get("name"))

    def rows(self, stage: str, seen: Tuple[str, ...] = ()) -> List[Dict[str, Any]]:
        """The steps of a stage in order, `{job, n, line, on}`: `n` is the number in this stage, `line` the line of steps.jsonl that tells of the step (of another stage, when the two
        have the step alike; None when nobody wrote the line of a step this stage adds)."""
        item = next((one for one in self.stages() if str(one.get("name")) == stage), None)
        if item is None or stage in seen:
            return []
        base, own = self.base_of(item), [line for line in self.steps if line.get("stage") == stage]
        if base == stage:
            return [{"job": line.get("job"), "n": str(line.get("n")), "line": line, "on": not line.get("off")} for line in own]
        out = self.rows(base, (*seen, stage))
        if str(item.get("steps")).startswith("same as "):
            return out

        def key(job: Any, n: Any) -> Tuple[str, str]:
            return str(job or "").lower(), str(n)

        mine = {key(line.get("job"), line.get("n")): line for line in own}
        told = dicts(item.get("differs"))
        of_base = {key(one.get("job"), one.get("of", one.get("n"))): one for one in told if one.get("is") != "added"}
        jobs: Dict[str, List[Dict[str, Any]]] = {}
        for row in out:
            one = of_base.get(key(row["job"], row["n"])) or {}
            if one.get("is") == "gone":
                continue
            line = mine.get(key(one.get("job"), one.get("n"))) if one.get("is") in ("on", "changed") else None
            on = {"on": True, "off": False}.get(str(one.get("is")), row["on"])
            jobs.setdefault(str(row["job"] or ""), []).append({**row, "line": line or row["line"], "on": on})
        for one in sorted((one for one in told if one.get("is") == "added"), key=lambda one: int(one["n"]) if str(one.get("n")).isdigit() else 0):
            line = mine.get(key(one.get("job"), one.get("n")))
            steps = jobs.setdefault(str(one.get("job") or ""), [])
            steps.insert(int(one["n"]) - 1 if str(one.get("n")).isdigit() else len(steps), {"job": one.get("job"), "n": "", "line": line, "on": not (line or {}).get("off")})
        return [{**row, "n": str(at)} for steps in jobs.values() for at, row in enumerate(steps, 1)]

    def runs_in(self, step: Dict[str, Any]) -> List[str]:
        """The stages in which this step is there and turned on."""
        if not self.placed:
            for item in self.stages():
                for row in self.rows(str(item.get("name"))):
                    if row["on"] and row["line"] is not None:
                        self.placed.setdefault(id(row["line"]), []).append(str(item.get("name")))
        return self.placed.get(id(step), [])


def load(folder: Path) -> Tuple[List[Pipeline], List[str]]:
    rows, bad = read_lines(folder / INDEX)
    lines = {str(row.get("pipeline")): row for row in rows}
    return [Pipeline(item, lines.get(item.name)) for item in sorted(folder.iterdir()) if item.is_dir() and not item.name.startswith((".", "_"))], bad


# --- paths: from what a step names to the files of a repository ----------------------------------------


def wide(glob: str) -> bool:
    """Too many wildcards: matching one path would take seconds. `kb check` says so."""
    return glob.count("**") > 3 or len(re.findall(r"\*+", glob)) > 6


def pattern(glob: str) -> "re.Pattern[str]":
    """`**` is any number of folders, `*` and `?` stay inside one name. A path that ends in `/` is everything below it. Case is ignored, as on the agents of a Windows team."""
    if wide(glob):
        return re.compile(r"(?!)")
    glob = glob.strip("/") + "/**" if glob.endswith("/") else glob
    out, at = "", 0
    while at < len(glob):
        if glob.startswith("**/", at):
            out, at = out + "(?:[^/]+/)*", at + 3
        elif glob.startswith("**", at):
            out, at = out + ".*", at + 2
        elif glob[at] in "*?":
            out, at = out + ("[^/]*" if glob[at] == "*" else "[^/]"), at + 1
        else:
            out, at = out + re.escape(glob[at]), at + 1
    return re.compile(out + r"\Z", re.IGNORECASE)


class Files:
    """The files of the target repositories on their base branch, read once each."""

    def __init__(self, root: Path) -> None:
        self.repos = {name.lower(): repo for name, repo in targets.load(root).repos.items() if not repo.knowledge_base}
        self.seen: Dict[str, List[str]] = {}
        self.failed: Dict[str, str] = {}

    def repo(self, name: str) -> Optional[str]:
        found = self.repos.get(name.lower())
        return found.name if found else None

    def of(self, name: str) -> List[str]:
        low = name.lower()
        if low not in self.seen:
            repo, self.seen[low] = self.repos[low], []
            try:
                self.seen[low] = [path for _sha, _size, path in gitread.listing(repo.path, repo.name, repo.base_ref)]
            except gitread.GitError as error:
                self.failed[repo.name] = str(error)
        return self.seen[low]

    def holding(self, path: str) -> List[str]:
        """Where a path that names no repository may be: the files that end like it."""
        rule = pattern("**/" + path.lstrip("/"))
        return [f"{repo.name}/{found}" for name, repo in self.repos.items() for found in self.of(name) if rule.match(found)]

    def match(self, name: str, glob: str) -> List[str]:
        rule = pattern(glob)
        return [path for path in self.of(name) if rule.match(path)]


def sources(pipe: Pipeline, files: Files, path: str) -> Tuple[List[Tuple[str, str]], str]:
    """([(repository, glob)], why not) of one path a step names: `<repository>/<path>`, or `<artifact alias>/<file in it>`."""
    if path == UNKNOWN:
        return [], say("kbcicd.path.unknown")
    if wide(path):
        return [], say("kbcicd.path.wide", path=path)
    first, _, rest = path.partition("/")
    for artifact in dicts(pipe.facts.get("artifacts")):
        if str(artifact.get("alias", "")).lower() != first.lower():
            continue
        if artifact.get("repo") and not artifact.get("packs"):
            first = str(artifact["repo"])
            break
        packs = [pack for pack in dicts(artifact.get("packs")) if pattern(str(pack.get("file", ""))).match(rest) or pattern(rest).match(str(pack.get("file", "")))]
        if not packs:
            return [], say("kbcicd.path.no_pack", path=path)
        out = []
        for pack in packs:
            for source in words(pack.get("from")):
                repo, _, glob = source.partition("/")
                if not files.repo(repo) or not glob or wide(glob):
                    return [], say("kbcicd.path.wide" if wide(glob) else "kbcicd.path.no_repo", path=source)
                out.append((str(files.repo(repo)), glob))
        return (out, "") if out else ([], say("kbcicd.path.no_pack", path=path))
    if not rest or not files.repo(first):
        return [], say("kbcicd.path.no_repo", path=path)
    return [(str(files.repo(first)), rest)], ""


def objects_by_path(root: Path) -> Dict[Tuple[str, str], List[Tuple[str, str]]]:
    """{(repository, path): [(domain, object id)]} from the index of every domain."""
    out: Dict[Tuple[str, str], List[Tuple[str, str]]] = {}
    for domain, folder in domainskills.domains(root).items():
        index = folder / kbstd.INDEX_FILE
        for row in read_lines(index)[0]:
            for source in dicts(row.get("sources")):
                key = (str(row.get("repo") or "").lower(), str(source.get("path") or "").lower())
                out.setdefault(key, []).append((domain, str(row.get("id"))))
    return out


# --- the questions ---------------------------------------------------------------------------------


def number(step: Dict[str, Any]) -> str:
    return f"#{step.get('n')} {step.get('step')}"


def carried(root: Path, pipe: Pipeline, step: Dict[str, Any], files: Files) -> Dict[str, Any]:
    """What a step deploys, by domain: how many files, and the objects when they are few."""
    known = objects_by_path(root)
    paths: Dict[Tuple[str, str], None] = {}
    unclear = []
    for path in words(step.get("deploys")):
        found, why = sources(pipe, files, path)
        if why:
            unclear.append(why)
        for repo, glob in found:
            hits = files.match(repo, glob)
            paths.update({(repo, hit): None for hit in hits})
            if not hits:
                unclear.append(files.failed.get(repo) or say("kbcicd.path.nothing", path=f"{repo}/{glob}"))
    domains: Dict[str, List[str]] = {}
    left = []
    for repo, path in paths:
        owners = known.get((repo.lower(), path.lower()))
        for domain, ident in owners or []:
            if ident not in domains.setdefault(domain, []):
                domains[domain].append(ident)
        if not owners:
            left.append(f"{repo}/{path}")
    out: Dict[str, Any] = {"files": len(paths), "objects_by_domain": {name: len(ids) for name, ids in sorted(domains.items())}}
    if 0 < sum(map(len, domains.values())) <= SHOWN:
        out["objects"] = sorted({ident for ids in domains.values() for ident in ids})
    if left:
        out["not_learned"] = {"files": len(left), "sample": sorted(left)[:5]}
    if unclear:
        out["unclear"] = unclear
    return out


def find_object(root: Path, query: str, files: Files) -> Tuple[List[Tuple[str, str, str, str]], str]:
    """[(id, domain, repository, path)] of what was asked for: a path, an object of a domain's index, or an object of the map."""
    first, _, rest = query.replace("\\", "/").partition("/")
    repo = files.repo(first) if rest else None
    known = objects_by_path(root)
    if repo:
        hits = [path for path in files.of(repo) if path.lower() == rest.lower()]
        return [(ident, domain, repo, path) for path in hits for domain, ident in known.get((repo.lower(), path.lower())) or [("", "")]], files.failed.get(repo, "")
    low = query.lower()
    rows = []
    for domain, folder in domainskills.domains(root).items():
        for row in read_lines(folder / kbstd.INDEX_FILE)[0]:
            for source in dicts(row.get("sources")):
                if source.get("path"):
                    rows.append((str(row.get("id")), domain, str(row.get("repo") or ""), str(source["path"])))
    for test in (lambda ident: ident == low, lambda ident: ident.split(":", 1)[-1] == low or ident.endswith("." + low)):
        hits = [row for row in rows if test(row[0].lower())]
        if hits:
            return hits, ""
    try:
        from . import kbgraph

        graph = kbgraph.need_map(root)
        return [(ident, "", str(graph.nodes[ident]["repo"]), str(graph.nodes[ident]["path"])) for ident in graph.lookup(query)], ""
    except Exception as error:  # noqa: BLE001 - no toolkit, no map: the domains' objects were looked at, and the answer says so
        return [], str(error)


def trace(root: Path, query: str, pipes: List[Pipeline], places: kbstages.Places) -> Dict[str, Any]:
    """`kb cicd <object>`: by which step of which pipeline it gets to which stage."""
    files = Files(root)
    found, why = find_object(root, query, files)
    idents = sorted({row[0] for row in found})
    if len(idents) > 1:
        return {"query": query, "matches": idents[:SHOWN], "total": len(idents), "next": say("kbcicd.many")}
    if not found:
        raise kbstd.KbError(say("kbcicd.no_object", query=query) + (f" ({why})" if why else ""))
    out: Dict[str, Any] = {"object": found[0][0] or query, "domain": ", ".join(sorted({row[1] for row in found if row[1]})) or None, "files": sorted({f"{repo}/{path}" for _id, _domain, repo, path in found}), "carried_by": []}
    unclear: List[str] = []
    for pipe in pipes:
        for step in pipe.steps:
            stages = pipe.runs_in(step)
            if stages and not step.get("deploys") and not step.get("does"):  # nobody read it yet
                unclear.append(f"{pipe.name} {step.get('stage')} {number(step)}")
            for key, role in (("carried_by", "deploys"), ("run_by", "runs")) if stages else ():
                for path in words(step.get(role)):
                    where, missing = sources(pipe, files, path)
                    if missing or any(repo in files.failed or not files.of(repo) for repo, _glob in where):
                        unclear.append(f"{pipe.name} {step.get('stage')} {number(step)}")
                    if any(repo.lower() == has.lower() and pattern(glob).match(file) for repo, glob in where for _id, _domain, has, file in found):
                        out.setdefault(key, []).append({"pipeline": pipe.name, "step": number(step), "stages": stages, "does": step.get("does"), "through": path,
                                                        "rerun": step.get("rerun"), "level": step.get("level"), **({"picks": step["picks"]} if step.get("picks") else {})})
                        break
    hit_in = {row["pipeline"] for key in ("carried_by", "run_by") for row in out.get(key) or []}
    if hit_in:
        out["servers"] = {pipe.name: " > ".join(places.said(item) for item in pipe.stages()) for pipe in pipes if pipe.name in hit_in}
        open_stages = [f"{pipe.name}: {', '.join(names)}" for pipe in pipes if pipe.name in hit_in for names in [kbstages.not_known(pipe.stages())] if names]
        if open_stages:
            out["servers_not_known"] = say("kbstages.next", stages="; ".join(open_stages))
    if unclear:
        out["files_not_clear_in"] = list(dict.fromkeys(unclear))[:SHOWN]
    hit = out["carried_by"] or out.get("run_by")
    out["next"] = say("kbcicd.trace.next") if hit else say("kbcicd.trace.unsure" if unclear else "kbcicd.trace.none", pipelines=", ".join(pipe.name for pipe in pipes) or "-")
    return out


def ask(root: Path, query: str = "", step: str = "", stage: str = "", folder: Optional[Path] = None) -> Dict[str, Any]:
    """`harness kb cicd`."""
    places = [folder.resolve()] if folder else folders(root)
    if folder and not places[0].is_dir():
        raise kbstd.KbError(say("kbcicd.no_folder", folder=folder))
    pipes = [pipe for place in places for pipe in load(place)[0]]
    if not pipes:
        raise kbstd.KbError(say("kbcicd.none"))
    if not query and (step or stage):
        raise kbstd.KbError(say("kbcicd.which", known=", ".join(item.name for item in pipes)))
    if not query:
        return {"pipelines": [{"pipeline": pipe.name, "what": pipe.line.get("what"), "stages": " > ".join(words(pipe.line.get("stages")))} for pipe in pipes], "next": say("kbcicd.list.next")}
    low = query.strip().lower()
    pipe = next((item for test in (lambda item: item.name, lambda item: item.facts.get("name"), lambda item: item.facts.get("definition")) for item in pipes if str(test(item)).lower() == low), None)
    if pipe is None:
        if step or stage:
            raise kbstd.KbError(say("kbcicd.no_pipeline", name=query, known=", ".join(item.name for item in pipes)))
        return trace(root, query, pipes, kbstages.Places(root, folder.resolve().parent / "systems" if folder else None))
    names = [str(item.get("name")) for item in pipe.stages()]
    if stage and stage.lower() not in [name.lower() for name in names]:
        raise kbstd.KbError(say("kbcicd.no_stage", stage=stage, known=", ".join(names)))
    here = next((name for name in names if name.lower() == stage.lower()), "")
    # the steps as one stage has them, with its own numbers; without a stage: every line, with the numbers of the stage it is written for
    shown = [row for row in pipe.rows(here) if row["line"] is not None] if here else [{"job": item.get("job"), "n": str(item.get("n")), "line": item, "on": bool(pipe.runs_in(item))} for item in pipe.steps]
    if step:
        wanted = step.strip().lstrip("#").lower()
        hits = [row for row in shown if row["n"] == wanted] or [row for row in shown if str(row["line"].get("step", "")).lower() == step.strip().lower()]
        # a stage with steps of its own counts them itself: the same number may be another step there
        mine = {id(row["line"]) for row in hits}
        others = [] if here else [f"{name}: #{row['n']} {row['line'].get('step')}{'' if row['on'] else ' (off)'}" for name in names for row in pipe.rows(name)
                                  if row["n"] == wanted and row["line"] is not None and id(row["line"]) not in mine]
        if not hits and others:
            raise kbstd.KbError(say("kbcicd.step_of_stage", step=step, pipeline=pipe.name, stages="; ".join(others), stage=others[0].partition(":")[0]))
        if not hits:
            raise kbstd.KbError(say("kbcicd.no_step", step=step, pipeline=pipe.name))
        files = Files(root)
        return {"pipeline": pipe.name, **({"same_number_elsewhere": others} if others else {}), "from": domainskills.shown_path(root, pipe.folder / STEPS), "steps": [{**row["line"], **({"in_stage": here, "n": row["n"], "on": row["on"]} if here else {}), "runs_in": pipe.runs_in(row["line"]),
                                                  **({"carries": carried(root, pipe, row["line"], files)} if words(row["line"].get("deploys")) else {})} for row in hits]}
    where = kbstages.Places(root, folder.resolve().parent / "systems" if folder else None)
    open_stages = kbstages.not_known(pipe.stages())
    groups: Dict[str, List[str]] = {}
    for row in shown:
        if row["on"]:
            head = " / ".join(str(part) for part in (here or row["line"].get("stage"), row["job"]) if part)
            groups.setdefault(head, []).append(f"#{row['n']} {row['line'].get('step')}: {row['line'].get('does') or '?'}")
    return {"pipeline": pipe.name, "from": domainskills.shown_path(root, pipe.folder / STEPS), "what": pipe.line.get("what"),
            "stages": [{"stage": item.get("name"), "servers": say("kbstages.not_known") if kbstages.servers_of(item) is None else [where.whole(name) for name in kbstages.servers_of(item) or []], **{key: item[key] for key in ("starts", "approval", "steps", "differs") if item.get(key)}} for item in pipe.stages() if not here or item.get("name") == here],
            **({"servers_not_known": say("kbstages.next", stages=", ".join(open_stages))} if open_stages else {}), "steps": groups, "card": domainskills.shown_path(root, pipe.folder / CARD), "next": say("kbcicd.steps.next", pipeline=pipe.name)}


# --- the form ---------------------------------------------------------------------------------------


def slug(heading: str) -> str:
    return re.sub(r"[^\w -]", "", heading.lower()).replace(" ", "-")


def repos_of(pipe: Pipeline) -> List[str]:
    """The repositories the artifacts are from, and those a build packs."""
    arts = dicts(pipe.facts.get("artifacts"))
    return sorted({str(one["repo"]) for one in arts if one.get("repo")} | {name.partition("/")[0] for one in arts for pack in dicts(one.get("packs")) for name in words(pack.get("from"))})


def check_pipeline(pipe: Pipeline, files: Files) -> Tuple[List[str], List[str]]:
    errors, warnings = list(pipe.bad), []
    card = pipe.folder / CARD
    if not card.is_file():
        errors.append(say("kbcicd.file_missing", file=CARD))
    elif len(card.read_text(encoding="utf-8", errors="replace").splitlines()) > CARD_LINES:
        warnings.append(say("kbcicd.card_long", limit=CARD_LINES))
    if card.is_file():
        text = re.sub(r"```.*?```", "x", card.read_text(encoding="utf-8", errors="replace"), flags=re.S)
        empty = [part.split("\n", 1)[0].strip() for part in re.split(r"^## ", text, flags=re.M)[1:] if not part.partition("\n")[2].strip()]
        if empty or re.search(r"^<[^>\n]+>\s*$", text, flags=re.M):
            errors.append(say("kbcicd.card_open", parts=", ".join(empty) or "<...>"))
    if not pipe.line:
        errors.append(say("kbcicd.not_in_index"))
    errors += [say("kbcicd.index_field", field=field) for field in INDEX_REQUIRED if pipe.line and not pipe.line.get(field)]
    if not pipe.facts:
        return errors + [say("kbcicd.file_missing", file=FACTS)], warnings
    stages = [str(item.get("name")) for item in pipe.stages()]
    errors += [say("kbcicd.index_differs", field=field, said=json.dumps(pipe.line.get(field)), real=json.dumps(real)) for field, real in (("stages", stages), ("definition", pipe.facts.get("definition")), ("repos", repos_of(pipe)))
               if pipe.line and pipe.line.get(field) != real]
    for item in pipe.stages():
        if pipe.base_of(item) not in stages:
            errors.append(say("kbcicd.stage_base", stage=item.get("name"), base=pipe.base_of(item)))
        errors += [say("kbcicd.differs", stage=item.get("name"), words=", ".join(CHANGES)) for row in item.get("differs") or [] if not isinstance(row, dict) or row.get("is") not in CHANGES]
    for artifact in dicts(pipe.facts.get("artifacts")):
        if artifact.get("check"):
            errors.append(say("kbcicd.artifact_check", alias=artifact.get("alias"), why=artifact["check"]))
        if artifact.get("repo") and not files.repo(str(artifact["repo"])):
            warnings.append(say("kbcicd.artifact_repo", alias=artifact.get("alias"), repo=artifact["repo"]))
        for source in [name for pack in dicts(artifact.get("packs")) for name in words(pack.get("from"))]:
            repo, _, glob = source.partition("/")
            if not files.repo(repo) or not glob or wide(glob):
                errors.append(say("kbcicd.path.wide" if wide(glob) else "kbcicd.path.no_repo", path=source))
            elif not files.match(repo, glob):
                (warnings if files.repo(repo) in files.failed else errors).append(files.failed.get(str(files.repo(repo))) or say("kbcicd.path.nothing", path=source))
    seen = set()
    unfilled: Dict[str, List[str]] = {}
    away = {str(name).lower() for one in dicts(pipe.facts.get("artifacts")) if one.get("repo") and not files.repo(str(one["repo"])) for name in (one["repo"], one.get("alias"))}
    headings = {slug(name) for name in kbstd.anchors(card)} if card.is_file() else set()
    for step in pipe.steps:
        at = f"{step.get('stage')} {number(step)}"
        short = " ".join(str(part) for part in (step.get("stage"), step.get("job"), f"#{step.get('n')}") if part)
        key = (step.get("stage"), step.get("job"), str(step.get("n")))
        if not step.get("n") or not step.get("step") or step.get("stage") not in stages:
            errors.append(say("kbcicd.step_field", step=at))
            continue
        if key in seen:
            errors.append(say("kbcicd.step_twice", step=at))
        seen.add(key)
        if step.get("off"):
            continue
        if step.get("check"):
            errors.append(say("kbcicd.step_check", step=at, why=step["check"]))
        for field in ("does", "rerun", "level"):
            if not step.get(field):
                unfilled.setdefault(field, []).append(short)
        if step.get("level") == "inferred" and not step.get("evidence"):
            unfilled.setdefault("evidence", []).append(short)
        if step.get("picks") and step["picks"] not in PICKS:
            errors.append(say("kbcicd.step_picks", step=at, words=", ".join(PICKS)))
        if step.get("rerun") and step["rerun"] not in RERUN or step.get("rerun") in ("yes", "no") and not step.get("why"):
            errors.append(say("kbcicd.step_rerun", step=at))
        if step.get("level") and step["level"] not in kbstd.LEVELS:
            errors.append(say("kbcicd.step_level", step=at, levels=", ".join(kbstd.LEVELS)))
        if step.get("more") and (str(step["more"]).partition("#")[0] != CARD or slug(str(step["more"]).partition("#")[2]) not in headings):
            errors.append(say("kbcicd.step_more", step=at, more=step["more"]))
        for path in words(step.get("runs")) + words(step.get("deploys")):
            found, why = sources(pipe, files, path)
            if why == say("kbcicd.path.no_repo", path=path) and not re.search(r"[*?]", path.split("/")[0]):
                held = files.holding(path)
                why += " " + say("kbcicd.path.held", places=", ".join(held[:3])) if held else ""
            if why:
                known = path.split("/")[0].lower() in away  # the definition names that repository: nothing to correct here, it is not registered (said once, above)
                (warnings if known or why in (say("kbcicd.path.no_pack", path=path), say("kbcicd.path.unknown")) else errors).append(f"{at}: {why}")
            for repo, glob in found:
                if not files.match(repo, glob):
                    (warnings if repo in files.failed else errors).append(f"{at}: " + (files.failed.get(repo) or say("kbcicd.path.nothing", path=f"{repo}/{glob}")))
    errors += [say("kbcicd.step_open", field=field, steps=", ".join(steps)) for field, steps in unfilled.items()]
    shot = read_json(pipe.folder.parent / SNAPSHOTS / f"{pipe.name}.json")
    if not shot:
        warnings.append(say("kbcicd.file_missing", file=f"{SNAPSHOTS}/{pipe.name}.json"))
    else:
        if len({str(value) for value in (shot.get("revision"), pipe.facts.get("revision"), pipe.line.get("revision", pipe.facts.get("revision")))}) > 1:
            errors.append(say("kbcicd.revision"))
        taken = shot.get("stages") if isinstance(shot.get("stages"), dict) else {}
        if set(taken) != set(stages):
            errors.append(say("kbcicd.snapshot_stages"))
        for stage in stages:
            there = dicts((taken.get(stage) or {}).get("steps"))
            rows = pipe.rows(stage)
            many = len({str(row.get("job")) for row in there}) > 1
            then = sorted((str(row.get("job")).lower() if many else "", str(row.get("n")), str(row.get("name")).lower(), bool(row.get("on"))) for row in there)
            now = sorted((str(row["job"] or "").lower() if many else "", row["n"], str((row["line"] or {}).get("step")).lower(), row["on"]) for row in rows)
            if then != now:
                errors.append(say("kbcicd.snapshot_steps", stage=stage))
            errors += [say("kbcicd.step_no_line", stage=stage, n=row["n"]) for row in rows if row["line"] is None]
    used = {id(row["line"]) for stage in stages for row in pipe.rows(stage)}
    errors += [say("kbcicd.step_unused", step=f"{step.get('stage')} {number(step)}") for step in pipe.steps if step.get("stage") in stages and id(step) not in used]
    for file in sorted(pipe.folder.iterdir()):
        if file.is_file() and file.suffix in kbstd.TEXT_SUFFIXES:
            hit = kbstd.LOCAL_PATH.search(file.read_text(encoding="utf-8", errors="replace"))
            if hit:
                errors.append(say("kb.local_path", file=file.name, found=hit.group(0)))
    return errors, warnings


def elsewhere(root: Path, folder: Path, name: str) -> bool:
    """A copy in a task's DEV/ holds the index of all pipelines and the folder of the one that is learned: the others are in the knowledge base itself."""
    return any(base.resolve() != folder.resolve() and (base / name / FACTS).is_file() for base in folders(root))


def check_folder(root: Path, folder: Path) -> Dict[str, Any]:
    """`cicd/` in the standard form? One result, shaped like a domain's."""
    pipes, errors = load(folder)
    warnings: List[str] = []
    files = Files(root)
    listed = [str(row.get("pipeline")) for row in read_lines(folder / INDEX)[0]]
    errors += [say("kbcicd.index_twice", name=name) for name in sorted({name for name in listed if listed.count(name) > 1})]
    errors += [say("kbcicd.index_gone", name=name) for name in sorted(set(listed) - {pipe.name for pipe in pipes}) if not elsewhere(root, folder, name)]
    shared, bad = read_lines(folder / SHARED)
    errors += bad
    errors += [say("kbcicd.shared_what", id=row.get("id")) for row in shared if not row.get("what")]
    known = {str(row.get("id")) for row in shared}
    where = kbstages.Places(root, folder.resolve().parent / "systems")
    for pipe in pipes:
        found, told = check_pipeline(pipe, files)
        wrong, open_ones = kbstages.check(pipe, where)
        found, told = found + wrong, told + open_ones
        found += [say("kbcicd.shared", id=ident) for ident in words(pipe.facts.get("uses")) if ident not in known]
        errors += [f"{pipe.name}: {text}" for text in found]
        warnings += [f"{pipe.name}: {text}" for text in told]
    return {"domain": FOLDER, "objects": len(pipes), "errors": errors, "warnings": warnings}


def check(root: Path) -> List[Dict[str, Any]]:
    """For `kb check`: the `cicd/` of every knowledge base that has one."""
    return [check_folder(root, folder) for folder in folders(root)]
