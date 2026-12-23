"""The sheet of one domain (smars-beta): what to read first, where the work starts, what code it was learned from, how it gets to each environment.

An agent gets it from `harness kb domain <name>`, and in the answer of `task set-domain`, instead of searching the files. A sheet has a fixed size whatever the
domain holds (`LINES`, `SHOWN`, the cuts below), and it starts no process: everything comes from the files of the knowledge base, so no git.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

from . import domainskills, kbcicd, kbstd, messages, miniyaml

LINES = 10  # the most lines a sheet has
SHOWN = 3  # names one line lists before it only counts ("+2 more")
WHAT_CHARS = 200  # of the domain's description
NAME_CHARS = 80  # of one id, type, repository, branch, pipeline or stage


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, **values)


def cut(value: Any, limit: int = NAME_CHARS) -> str:
    """One line of at most `limit` characters."""
    text = " ".join(str("" if value is None else value).split())
    return text if len(text) <= limit else text[:limit - 3].rstrip() + "..."


def listed(items: List[str], separator: str = ", ") -> str:
    """The first `SHOWN` items, then how many more."""
    more = [say("kbdomain.more", count=len(items) - SHOWN)] if len(items) > SHOWN else []
    return separator.join(items[:SHOWN] + more)


def staged(names: List[str]) -> str:
    """The stages in their order. Too many: the first ones and the last (production is at the end), and how many are between."""
    if len(names) > SHOWN:
        names = names[:SHOWN - 1] + [say("kbdomain.more", count=len(names) - SHOWN), names[-1]]
    return " > ".join(names)


def spec_of(folder: Path) -> Dict[str, Any]:
    """domain.yaml as a mapping; empty when the domain has none (a folder that only holds skills, say)."""
    path = folder / kbstd.DOMAIN_FILE
    if not path.is_file():
        return {}
    try:
        data = miniyaml.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        raise kbstd.KbError(say("kbdomain.unreadable", file=kbstd.DOMAIN_FILE, error=cut(error, WHAT_CHARS))) from None
    if not isinstance(data, dict):
        raise kbstd.KbError(say("kbdomain.unreadable", file=kbstd.DOMAIN_FILE, error=say("kbdomain.not_mapping")))
    return data


def read_first(root: Path, folder: Path, rows: List[Dict[str, Any]]) -> str:
    parts = []
    page = folder / "architecture.md"
    if page.is_file():
        parts.append(domainskills.shown_path(root, page))
    if rows:
        kinds = sorted(Counter(cut(row.get("type") or "?") for row in rows).items(), key=lambda item: (-item[1], item[0]))
        counted = listed([f"{number} {kind}" for kind, number in kinds])
        parts += [say("kbdomain.objects", count=len(rows), types=counted), say("kbdomain.card")]
    return "; ".join(parts)


def starts_at(spec: Dict[str, Any]) -> str:
    return listed([cut(item) for item in kbcicd.words(spec.get("entry_points")) if item.strip()])


def code(spec: Dict[str, Any], domain: str) -> str:
    found = []
    for source in kbcicd.dicts(spec.get("sources")):
        if not source.get("repo"):
            continue
        branch, commit = source.get("branch"), str(source.get("commit") or "")[:7]
        found.append(cut(source["repo"]) + (f"@{cut(branch)}" if branch else "") + (f" {commit}" if commit else ""))
    return say("kbdomain.code", sources=listed(found), domain=domain) if found else ""


def deployed(root: Path, rows: List[Dict[str, Any]]) -> Tuple[List[Tuple[str, List[str], int]], List[str], int]:
    """([(pipeline, its stages, how many of the domain's objects it deploys)], the pipelines that could not be read, how many objects the domain has).

    The paths a step deploys are matched with the paths in the domain's own index: no file of a repository is listed."""
    paths: Dict[str, Dict[str, Set[str]]] = {}  # repository -> path of an object's source -> the ids learned from it
    idents: Set[str] = set()
    for row in rows:
        ident = str(row.get("id"))
        idents.add(ident)
        for source in kbcicd.dicts(row.get("sources")):
            if source.get("path"):
                paths.setdefault(str(row.get("repo") or "").lower(), {}).setdefault(str(source["path"]), set()).add(ident)
    places = kbcicd.folders(root)
    if not idents or not places:
        return [], [], len(idents)
    files = kbcicd.Files(root)  # only for the names of the registered repositories
    found: List[Tuple[str, List[str], int]] = []
    broken: List[str] = []
    for pipe in (pipe for place in places for pipe in kbcicd.load(place)[0]):
        try:
            globs: Dict[str, Set[str]] = {}
            for step in pipe.steps:
                if pipe.runs_in(step):
                    for path in kbcicd.words(step.get("deploys")):
                        for repo, glob in kbcicd.sources(pipe, files, path)[0]:
                            globs.setdefault(repo.lower(), set()).add(glob)
            hit: Set[str] = set()
            for repo, wanted in globs.items():
                rule = re.compile("|".join(f"(?:{kbcicd.pattern(glob).pattern})" for glob in sorted(wanted)), re.IGNORECASE)  # one pass over the objects, however many steps
                for path, owners in paths.get(repo, {}).items():
                    if rule.match(path):
                        hit |= owners
            if hit:
                found.append((pipe.name, [cut(stage.get("name")) for stage in pipe.stages()], len(hit)))
        except (AttributeError, KeyError, TypeError, ValueError):  # a file of a form nothing expects: the other pipelines still count
            broken.append(pipe.name)
    return sorted(found, key=lambda item: (-item[2], item[0].lower())), broken, len(idents)


def cicd(root: Path, rows: List[Dict[str, Any]]) -> str:
    found, broken, total = deployed(root, rows)
    parts = [say("kbdomain.deploys", pipeline=cut(name), stages=staged(stages) or "?", count=count, total=total) for name, stages, count in found]
    parts += [say("kbdomain.pipeline.broken", pipeline=cut(name)) for name in broken]
    if not parts:
        return ""
    name = found[0][0] if len(found) == 1 and not broken else "<pipeline>"
    return f"{listed(parts, '; ')}; harness kb cicd " + (f'"{name}"' if " " in name else name)


def resolve(root: Path, name: str) -> Tuple[str, Path]:
    known = domainskills.domains(root)
    found = domainskills.find(known, name.strip())
    if found is None:
        raise kbstd.KbError(say("kbdomain.unknown", name=cut(name), known=", ".join(known) or "-"))
    return found, known[found]


def sheet(root: Path, name: str) -> Dict[str, Any]:
    """`harness kb domain <name>`: {"domain", "what", "lines", "next"}. `name` in any case. A line with nothing to say is left out."""
    domain, folder = resolve(root, name)
    spec = spec_of(folder)
    rows = kbcicd.read_lines(folder / kbstd.INDEX_FILE)[0]
    said = ((say("kbdomain.label.read_first"), read_first(root, folder, rows)), (say("kbdomain.label.starts_at"), starts_at(spec)),
            (say("kbdomain.label.code"), code(spec, domain)), (say("kbdomain.label.cicd"), cicd(root, rows)))
    lines = [f"{label}: {text}" for label, text in said if text]
    return {"domain": domain, "what": cut(spec.get("description"), WHAT_CHARS), "lines": lines[:LINES], "next": say("kbdomain.next" if lines else "kbdomain.next.empty")}


def pointer(root: Path, names: List[str]) -> str:
    """One sentence for a task whose domains are set already: it names `harness kb domain <d>` for each known one. "" when none is known."""
    known = domainskills.domains(root)
    found = [domain for domain in (domainskills.find(known, str(name)) for name in names) if domain]
    return say("kbdomain.pointer", commands=", ".join(f"`harness kb domain {domain}`" for domain in dict.fromkeys(found))) if found else ""
