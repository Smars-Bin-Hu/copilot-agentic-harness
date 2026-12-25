"""The sheet of one domain (smars-beta): what to read first, where the work starts, what code it was learned from, how it gets to each environment,
and the business systems it runs on.

An agent gets it from `harness kb domain <name>`, and in the answer of `task set-domain`, instead of searching the files. A sheet has a fixed size whatever the
domain holds (`LINES`, `SHOWN`, the cuts below), and it starts no process: everything comes from the files of the knowledge base, so no git and no look at the
connections (whether an alias exists is `kb check`'s business).
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

from . import domainskills, kbcicd, kbstages, kbstd, kbsystems, messages, miniyaml

LINES = 10  # the most lines a sheet has
SHOWN = 3  # names one line lists before it only counts ("+2 more")
STAGES = 8  # stages of a pipeline it names: the four environments fit whole, each with an old and a new server
WHAT_CHARS = 200  # of the domain's description
NAME_CHARS = 80  # of one id, type, repository, branch, pipeline or stage
SYSTEM_CHARS = 440  # of one system line, its label included
PART_CHARS = 40  # of one code, role, name, server or connection in a system line: it holds several of them


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, **values)


def cut(value: Any, limit: int = NAME_CHARS) -> str:
    """One line of at most `limit` characters."""
    text = " ".join(str("" if value is None else value).split())
    return text if len(text) <= limit else text[:limit - 3].rstrip() + "..."


def listed(items: List[str], separator: str = ", ", shown: int = SHOWN) -> str:
    """The first `shown` items, then how many more."""
    more = [say("kbdomain.more", count=len(items) - shown)] if len(items) > shown else []
    return separator.join(items[:shown] + more)


def staged(names: List[str]) -> str:
    """The stages in their order. Too many: the first ones and the last (production is at the end), and how many are between."""
    if len(names) > STAGES:
        names = names[:STAGES - 2] + [say("kbdomain.more", count=len(names) - STAGES + 1), names[-1]]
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
    found = [item.strip() for item in kbcicd.words(spec.get("entry_points")) if item.strip()]
    if not found:
        return ""
    one = found[0] if len(found) == 1 and len(found[0]) <= NAME_CHARS and '"' not in found[0] else ""  # the command gets the id whole or not at all: a cut id finds nothing
    return say("kbdomain.starts", ids=listed([cut(item) for item in found]), id=(f'"{one}"' if re.search(r"\s", one) else one) or "<id>")


def code(spec: Dict[str, Any], domain: str) -> str:
    found = []
    for source in kbcicd.dicts(spec.get("sources")):
        if not source.get("repo"):
            continue
        branch, commit = source.get("branch"), str(source.get("commit") or "")[:7]
        found.append(cut(source["repo"]) + (f"@{cut(branch)}" if branch else "") + (f" {commit}" if commit else ""))
    return say("kbdomain.code", sources=listed(found), domain=domain) if found else ""


def with_servers(stages: List[Dict[str, Any]], places: kbstages.Places) -> str:
    """The stages in their order, each with the server it deploys to. Where nobody wrote it the line says so: a stage's name does not say its server."""
    if len(kbstages.not_known(stages)) == len(stages):
        return say("kbdomain.stages.bare", stages=staged([cut(stage.get("name")) for stage in stages]) or "?")
    return staged([cut(places.said(stage)) for stage in stages])


def deployed(root: Path, rows: List[Dict[str, Any]]) -> Tuple[List[Tuple[str, List[Dict[str, Any]], int]], List[str], int]:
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
    found: List[Tuple[str, List[Dict[str, Any]], int]] = []
    broken: List[str] = []
    for pipe in (pipe for place in places for pipe in kbcicd.load(place)[0]):
        if pipe.bad or not pipe.facts:  # its files cannot be read: what it deploys cannot be counted, and saying nothing would read as "no pipeline"
            broken.append(pipe.name)
            continue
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
                found.append((pipe.name, pipe.stages(), len(hit)))
        except (AttributeError, KeyError, TypeError, ValueError):  # a file of a form nothing expects: the other pipelines still count
            broken.append(pipe.name)
    return sorted(found, key=lambda item: (-item[2], item[0].lower())), broken, len(idents)


def cicd(root: Path, rows: List[Dict[str, Any]]) -> str:
    found, broken, total = deployed(root, rows)
    places = kbstages.Places(root) if found else None
    parts = [say("kbdomain.deploys", pipeline=cut(name), stages=with_servers(stages, places), count=count, total=total) for name, stages, count in found]
    parts += [say("kbdomain.pipeline.broken", pipeline=cut(name)) for name in broken]
    if not parts:
        return ""
    name = found[0][0] if len(found) == 1 and not broken else "<pipeline>"
    return f"{listed(parts, '; ')}; harness kb cicd " + (f'"{name}"' if " " in name else name)


def door(found: Dict[str, Any], shown: int) -> str:
    """One server of one environment, and the connections into it."""
    aliases = listed([cut(alias, PART_CHARS) for alias in found["connections"]], shown=shown) or say("kbdomain.system.no_connection")
    where = " ".join(part for part in (cut(found["env"], PART_CHARS), cut(found["server"], PART_CHARS), found["status"] and f"[{found['status']}]") if part)
    return say("kbdomain.system.door", where=where, connections=aliases)


def doors_within(found: List[Dict[str, Any]], room: int) -> str:
    """Every server in at most `room` characters. Too long: one connection a server; still too long: the first servers and the last (production is at the end)."""
    for shown in (SHOWN, 1):
        parts = [door(item, shown) for item in found]
        text = " \u00b7 ".join(parts)
        if len(text) <= room:
            return text
    for keep in range(len(parts) - 2, -1, -1):
        text = " \u00b7 ".join(parts[:keep] + [say("kbdomain.more", count=len(parts) - keep - 1), parts[-1]])
        if len(text) <= room:
            break
    return text


def system_line(root: Path, entry: Dict[str, Any]) -> str:
    """One system of `systems:`, without the label."""
    system = entry["system"]
    if system is None:
        return say("kbdomain.system.unregistered", name=cut(entry["name"]))
    if system.bad:
        return say("kbdomain.system.broken", name=cut(entry["name"]))
    roles = ", ".join(cut(role, PART_CHARS) for role in entry["roles"][:SHOWN])
    name = str(system.name or "").rstrip(". ")
    head = " ".join(part for part in (cut(system.code, PART_CHARS), say("kbdomain.system.role", role=roles) if roles else "", cut(name, PART_CHARS) if name.lower() != system.code.lower() else "") if part)  # a name that is only the code again is not said twice
    asked = system.code if len(system.code) <= PART_CHARS and kbsystems.CODE.match(system.code) else ""  # the next command gets the code whole or not at all: a cut code finds nothing
    found = kbsystems.doors(root, system)
    if not found:
        return say("kbdomain.system", head=head, doors=say("kbdomain.system.no_server"), code=asked).rstrip()
    room = SYSTEM_CHARS - len(say("kbdomain.label.system") + ": " + say("kbdomain.system", head=head, doors="", code=asked))
    return say("kbdomain.system", head=head, doors=doors_within(found, room), code=asked).rstrip()


def systems(root: Path, folder: Path) -> List[str]:
    """The lines of the systems the domain names, in the order of `systems:`: at most `SHOWN`, then one that says how many more.
    A system named twice (once as a source, once as a target) is one line with both roles. None named, or an entry that cannot be read: a line says so. A line that is
    only missing sends an agent searching the files for it (seen with a real one, 2026-12-23)."""
    found: Dict[str, Dict[str, Any]] = {}
    for entry in kbsystems.of_domain(root, folder):
        one = found.setdefault(entry["name"].lower(), dict(entry, roles=[]))
        if entry["role"] and entry["role"] not in one["roles"]:
            one["roles"].append(entry["role"])
    lines = [system_line(root, entry) for entry in list(found.values())[:SHOWN]]
    if len(found) > SHOWN:
        lines.append(say("kbdomain.system.more", count=len(found) - SHOWN))
    if kbsystems.unread(kbsystems.spec_of(folder)):
        lines.append(say("kbdomain.system.unread"))
    if not lines and (folder / kbstd.DOMAIN_FILE).is_file():
        lines.append(say("kbdomain.system.none"))
    return lines


def resolve(root: Path, name: str) -> Tuple[str, Path]:
    known = domainskills.domains(root)
    found = domainskills.find(known, name.strip())
    if found is None:
        raise kbstd.KbError(say("kbdomain.unknown", name=cut(name), known=", ".join(known) or "-"))
    return found, known[found]


def every(root: Path) -> Dict[str, Any]:
    """`harness kb domain` with no name: a line per domain, what it is for behind its name. Which domains there are is read here, not asked of the user."""
    lines = []
    for domain, folder in domainskills.domains(root).items():
        try:
            what = cut(spec_of(folder).get("description"), WHAT_CHARS)
        except Exception:  # noqa: BLE001 - one broken domain.yaml must not hide the others
            what = say("kbdomain.list.broken")
        lines.append(f"{domain}: {what}" if what else domain)
    return {"domains": lines, "next": say("kbdomain.list.next" if lines else "kbdomain.list.none")}


def sheet(root: Path, name: str) -> Dict[str, Any]:
    """`harness kb domain <name>`: {"domain", "what", "lines", "next"}. `name` in any case. A line with nothing to say is left out."""
    domain, folder = resolve(root, name)
    spec = spec_of(folder)
    rows = kbcicd.read_lines(folder / kbstd.INDEX_FILE)[0]
    said = ((say("kbdomain.label.read_first"), read_first(root, folder, rows)), (say("kbdomain.label.starts_at"), starts_at(spec)),
            (say("kbdomain.label.code"), code(spec, domain)), (say("kbdomain.label.cicd"), cicd(root, rows)),
            *((say("kbdomain.label.system"), line) for line in systems(root, folder)))
    lines = [f"{label}: {text}" for label, text in said if text]
    return {"domain": domain, "what": cut(spec.get("description"), WHAT_CHARS), "lines": lines[:LINES], "next": say("kbdomain.next" if lines else "kbdomain.next.empty")}


def overview(root: Path, names: List[str]) -> List[Dict[str, Any]]:
    """The sheet of each domain, for the answer of the command that sets a task's domains. One that cannot be made says why in its place: the domains are set all the same."""
    out: List[Dict[str, Any]] = []
    for name in names:
        try:
            found = sheet(root, name)
            out.append({key: found[key] for key in ("domain", "what", "lines")})
        except Exception as error:  # noqa: BLE001 - a broken knowledge base file must not fail the command
            out.append({"domain": name, "what": "", "lines": [say("kbdomain.failed", why=cut(error, WHAT_CHARS))]})
    return out


def pointer(root: Path, names: List[str]) -> str:
    """One sentence for a task whose domains are set already: it names `harness kb domain <d>` for each known one. "" when none is known."""
    known = domainskills.domains(root)
    found = [domain for domain in (domainskills.find(known, str(name)) for name in names) if domain]
    return say("kbdomain.pointer", commands=", ".join(f"`harness kb domain {domain}`" for domain in dict.fromkeys(found))) if found else ""
