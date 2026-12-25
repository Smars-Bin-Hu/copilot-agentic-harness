"""The `systems/` part of the knowledge base: the business systems, and in each environment the server, its operating system, its services and the connections into them.

  <knowledge base>/systems/
    <code>/            the system's code in lower case
      system.json      the facts: what the system is, and one record per server
      system.md        what explains: who may get in, traps, not known

The contract is `.harness/contracts/kb/systems.md`. A service that has connections does not repeat their host and port: `harness kb system` takes them from the connections when it
answers. Nothing here reaches a server or starts a program.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import connections, connhosts, domainskills, kbstd, messages, miniyaml, targets

FOLDER, FACTS, CARD = "systems", "system.json", "system.md"
ENVS = ("dev", "ist", "qat", "prod")
KIND_WORDS = {"netdrive": "share"}  # a folder others can reach is one thing, with a connection into it or without
CARD_LINES = 60
WHO_LINES = 8  # of `## Who may get in` that `kb system <code>` repeats
WHO_CHARS = 480  # of one of them
SECTIONS = ("Who may get in", "Traps", "Not known")
# The fields are closed: a key that is not here is an error, and that is how an account or a password stays out.
SYSTEM_KEYS = ("schema_version", "code", "name", "what", "servers", "updated", "generated_by")
SERVER_KEYS = ("env", "name", "aliases", "status", "os", "services", "level", "evidence")
STATUS = ("coming", "retiring")  # a server in use has none
SERVICE_KEYS = ("connections", "kind", "host", "port", "what", "instance", "version")
CODE = re.compile(r"[A-Za-z0-9_-]+\Z")
LEFT = re.compile(r"<[^<>\n]+>\Z")  # a value that is, as a whole, still the template's `<...>`; `<X64>` inside what a server said of itself is none
ADDRESS = re.compile(r"[0-9.]+\Z")
HOST = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\Z")  # a name or an address, nothing with it
TASK_FILE = re.compile(r"(?:\bRUNS|\.workspace)[/\\]\S*")  # a file of the task that wrote the record: the task's folder does not stay with the knowledge base
LEFT_LINE = re.compile(r"^[ \t]*(?:#+[ \t]+)?<[^>\n]+>[ \t]*$", re.M)


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, **values)


# --- reading ----------------------------------------------------------------------------------------


def text_of(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def dicts(value: Any) -> List[Dict[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def words(value: Any) -> List[str]:
    return [item for item in value if isinstance(item, str) and item] if isinstance(value, list) else []


def read_facts(path: Path) -> Tuple[Dict[str, Any], List[str]]:
    """(the facts, why they could not be read)."""
    if not path.is_file():
        return {}, [say("kbsystems.file_missing", file=path.name)]
    try:
        found = json.loads(path.read_text(encoding="utf-8-sig"))  # an editor on Windows may put a mark in front
    except (OSError, ValueError, RecursionError) as error:
        return {}, [say("kbsystems.not_json", file=path.name, error=error)]
    if not isinstance(found, dict):
        return {}, [say("kbsystems.not_object", file=path.name)]
    return found, []


def env_order(server: Dict[str, Any]) -> Tuple[int, int]:
    """By environment; within one the server in use first, the one on its way out last: a reader takes the first."""
    env, status = server.get("env"), text_of(server.get("status"))
    return ENVS.index(env) if env in ENVS else len(ENVS), STATUS.index(status) + 1 if status in STATUS else 0


def status_said(server: Dict[str, Any], beside: List[Dict[str, Any]]) -> str:
    """What `status` means, in words; of a server without one, `in use` when another of its environment has one. `retiring` alone was read past: an agent answered with the old server,
    which still had the connection (seen 2026-12-25)."""
    status = text_of(server.get("status"))
    if status in STATUS:
        return say("kbsystems.status.retiring" if status == "retiring" else "kbsystems.status.coming")
    return say("kbsystems.status.in_use") if any(one.get("env") == server.get("env") and text_of(one.get("status")) in STATUS for one in beside) else ""


def which(servers: List[Dict[str, Any]], stages: Dict[str, List[str]]) -> List[str]:
    """A line per environment with a server in use and another that is not: which one a question about the environment means."""
    out = []
    for env in ENVS:
        here = [server for server in servers if server.get("env") == env]
        used, others = ([text_of(server.get("name")) for server in here if (text_of(server.get("status")) in STATUS) is wanted] for wanted in (False, True))
        if used and others:
            into = [stage for name in used for stage in stages.get(name.lower(), [])]
            out.append(say("kbsystems.which_server", env=env, used=", ".join(used), stages=say("kbsystems.deployed_by", stages=", ".join(into)) if into else say("kbsystems.stage_open"), others="; ".join(f"{text_of(one.get('name'))}: {status_said(one, here)}" for one in here if text_of(one.get("status")) in STATUS)))
    return out


class System:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.facts, self.bad = read_facts(folder / FACTS)
        self.code = text_of(self.facts.get("code")) or folder.name
        self.name = text_of(self.facts.get("name"))
        self.what = text_of(self.facts.get("what"))
        self.servers = sorted(dicts(self.facts.get("servers")), key=env_order)

    def environments(self) -> List[str]:
        """The environments that have a server, in the order of ENVS."""
        return [env for env in ENVS if any(server.get("env") == env for server in self.servers)]


def folders(root: Path) -> List[Path]:
    return [base / FOLDER for _name, base in targets.knowledge_bases(root) if (base / FOLDER).is_dir()]


def load(folder: Path) -> List[System]:
    try:
        items = sorted(folder.iterdir())
    except OSError:
        return []
    return [System(item) for item in items if item.is_dir() and not item.name.startswith((".", "_"))]


def by_code(systems: List[System]) -> Dict[str, System]:
    """{code in lower case: System}; of two with one code, the first."""
    found: Dict[str, System] = {}
    for system in systems:
        found.setdefault(system.code.lower(), system)
    return found


def known(root: Path) -> Dict[str, System]:
    return by_code([system for folder in folders(root) for system in load(folder)])


def named(spec: Dict[str, Any]) -> List[Tuple[str, str]]:
    """[(name, role)] of `systems:` of a loaded domain.yaml; a name alone (`- ORDS`) is read too."""
    listed = spec.get("systems")
    out = []
    for item in listed if isinstance(listed, list) else []:
        entry = item if isinstance(item, dict) else {"name": item}
        if text_of(entry.get("name")):
            out.append((text_of(entry.get("name")), text_of(entry.get("role"))))
    return out


def spec_of(domain_folder: Path) -> Dict[str, Any]:
    try:
        found = miniyaml.loads((domain_folder / kbstd.DOMAIN_FILE).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):  # `kb check` says what is wrong with it
        return {}
    return found if isinstance(found, dict) else {}


def of_domain(root: Path, domain_folder: Path) -> List[Dict[str, Any]]:
    listed = named(spec_of(domain_folder))
    systems = known(root) if listed else {}
    return [{"name": name, "role": role, "system": systems.get(name.lower())} for name, role in listed]


def aliases_of(server: Dict[str, Any]) -> List[str]:
    return list(dict.fromkeys(alias for service in dicts(server.get("services")) for alias in words(service.get("connections"))))


def doors(root: Path, system: System) -> List[Dict[str, Any]]:
    return [{"env": text_of(server.get("env")), "server": text_of(server.get("name")), "status": status_said(server, system.servers), "connections": aliases_of(server)} for server in system.servers]


def unregistered(root: Path, spec: Dict[str, Any], beside: Optional[Path] = None) -> List[str]:
    listed = [name for name, _role in named(spec)]
    if not listed:
        return []
    have = set(known(root))
    if beside is not None:
        have |= set(by_code(load(beside)))
    return list(dict.fromkeys(name for name in listed if name.lower() not in have))


def unread(spec: Dict[str, Any]) -> List[str]:
    """What `systems:` of a loaded domain.yaml holds that `named` cannot read, as errors: left alone, such an entry is a link that is silently lost."""
    listed = spec.get("systems")
    if listed in (None, "", []):
        return []
    if not isinstance(listed, list):
        return [say("kbsystems.systems_form")]
    return [say("kbsystems.systems_entry", number=number) for number, item in enumerate(listed, 1) if not text_of(item.get("name") if isinstance(item, dict) else item)]


def of_domain_errors(root: Path, spec: Dict[str, Any], beside: Optional[Path] = None) -> List[str]:
    """For the check of a domain: what is wrong with its `systems:`."""
    return unread(spec) + [say("kbsystems.unregistered", name=name) for name in unregistered(root, spec, beside)]


def parked(root: Path, domain: Dict[str, Any], folder: Path) -> List[str]:
    """For `kb migrate`: the form before the standard named systems freely. One that no folder registers leaves `systems:` of the migrated domain.yaml and becomes an
    open question: the domain passes the check, and the name is not lost. The names that were moved."""
    out = unregistered(root, domain, folder.resolve().parent.parent / FOLDER)
    gone = {name.lower() for name in out}
    for item in dicts(domain.get("systems")):
        name = text_of(item.get("name"))
        if name.lower() in gone:
            said = ", ".join(part for part in (text_of(item.get("type")), text_of(item.get("role"))) if part)
            note = f"The form before the standard named the system `{name}`" + (f" ({said})" if said else "") + ". No folder under systems/ registers it: learn the system (skill `generic-kb-system-learn`), then name it in `systems:`."
            domain.setdefault("open_questions", []).append({"id": "system-" + (re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "unnamed"), "level": "unknown", "note": note})
    if isinstance(domain.get("systems"), list):  # an entry with no name goes too: it carries nothing the standard can keep, and the check refuses it
        kept = [item for item in domain["systems"] if isinstance(item, dict) and text_of(item.get("name")) and text_of(item.get("name")).lower() not in gone]
        if len(kept) != len(domain["systems"]):
            domain["systems"] = kept
    return out


# --- the connections --------------------------------------------------------------------------------


def field(server: Dict[str, Any], kinds: Dict[str, Dict[str, Any]], name: str) -> str:
    """`host` or `port` of a connection, the port's default from its type; "" when its type has no such field."""
    kind = kinds.get(str(server.get("type")))
    fields = kind.get("fields") if kind else None
    if isinstance(fields, dict) and name not in fields:
        return ""
    given = str(server.get(name) or "").strip()
    if given or not isinstance(fields, dict) or not isinstance(fields.get(name), dict):
        return given
    return str(fields[name].get("default") or "").strip()


# --- the names of a server --------------------------------------------------------------------------


def host_asked(text: str) -> str:
    """The host in what people and code write for a server (`tcp:ords-dev,5150`, `ORDSDEV01\\INST`, `ords-dev:5150`), in lower case."""
    return re.split(r"[,:\\]", re.sub(r"^(?:tcp|np|lpc|admin):", "", text.strip().strip("\\/").lower()), maxsplit=1)[0].strip()


def names_of(server: Dict[str, Any], listed: Dict[str, Dict[str, Any]], kinds: Dict[str, Dict[str, Any]], more: Dict[str, List[str]]) -> List[str]:
    """Every host name that leads to this server, in lower case: its own, its `aliases`, what its connections dial, and `more`: the other addresses of those connections (`connhosts.others`)."""
    dialed = [name for alias in aliases_of(server) if alias in listed for name in (field(listed[alias], kinds, "host"), *more.get(alias, []))]
    return list(dict.fromkeys(name.lower() for name in [text_of(server.get("name")), *words(server.get("aliases")), *dialed] if name))


def servers_called(root: Path, systems: Dict[str, System], name: str) -> List[Tuple[System, Dict[str, Any]]]:
    """The servers a host name leads to. An exact name wins over one that differs by its DNS domain."""
    host = host_asked(name)
    if not host:
        return []
    listed, kinds = connections.listed(root), connections.types(root)
    more = connhosts.others(listed, kinds)
    every = [(system, server, names_of(server, listed, kinds, more)) for _key, system in sorted(systems.items()) for server in system.servers]
    return [(system, server) for system, server, names in every if host in names] or [(system, server) for system, server, names in every if any(connhosts.same(host, item) for item in names)]


# --- the question -----------------------------------------------------------------------------------


def domains_of(root: Path) -> Dict[str, List[Tuple[str, str]]]:
    """{code in lower case: [(domain, role)]}, worked out from the domain.yaml of every domain."""
    out: Dict[str, Dict[str, str]] = {}
    for domain, folder in domainskills.domains(root).items():
        for name, role in named(spec_of(folder)):
            out.setdefault(name.lower(), {}).setdefault(domain, role)
    return {code: list(found.items()) for code, found in out.items()}


def repos_of(root: Path) -> Dict[str, Dict[str, List[str]]]:
    """{code in lower case: {repository: [the other systems it may belong to instead]}}, worked out from the domains: the repositories a domain was learned from are those of its system.
    A domain of two systems does not say whose a repository is; another domain with that repository and one system does."""
    seen = []
    for _domain, folder in domainskills.domains(root).items():
        spec = spec_of(folder)
        codes = list(dict.fromkeys(name.lower() for name, _role in named(spec)))
        seen.append((codes, list(dict.fromkeys(text_of(source.get("repo")) for source in dicts(spec.get("sources")) if text_of(source.get("repo"))))))
    alone: Dict[str, set] = {}
    for codes, repos in seen:
        for repo in repos if len(codes) == 1 else []:
            alone.setdefault(repo.lower(), set()).add(codes[0])
    out: Dict[str, Dict[str, List[str]]] = {}
    for codes, repos in seen:
        for repo in repos:
            owners = [code for code in codes if code in alone.get(repo.lower(), ())] or codes
            for code in owners:
                out.setdefault(code, {}).setdefault(repo, [other for other in owners if other != code])
    return out


def shown_service(server: Dict[str, Any], service: Dict[str, Any], listed: Dict[str, Dict[str, Any]], kinds: Dict[str, Dict[str, Any]], more: Dict[str, List[str]]) -> Dict[str, Any]:
    aliases = words(service.get("connections"))
    there = [listed[alias] for alias in aliases if alias in listed]
    kind = str(there[0].get("type") or "") if there else ""
    out: Dict[str, Any] = {"kind": KIND_WORDS.get(kind, kind) if there else text_of(service.get("kind")) or say("kbsystems.kind_unknown")}
    if aliases:
        host, port = (field(there[0], kinds, "host"), field(there[0], kinds, "port")) if there else ("", "")
    else:
        port = str(service.get("port") or "").strip()
        host = text_of(service.get("host")) or (text_of(server.get("name")) if port else "")
    if host:
        out["address"] = f"{host}:{port}" if port else host
    other = list(dict.fromkeys(name for alias in aliases for name in more.get(alias, [])))
    if other:
        out["other_hosts"] = other
    out.update({key: service[key] for key in ("instance", "version", "what") if service.get(key)})
    doors_in = []
    for alias in aliases:
        item = listed.get(alias)
        label = say("kbsystems.unlisted") if item is None else str(item.get("label") or item.get("system") or "")  # a network drive has a `system`, not a label
        doors_in.append(f"{alias} ({label})" if label else alias)
    out["connections"] = doors_in
    if not aliases:
        out["agent"] = say("kbsystems.no_entry")
    return out


def who(system: System, card: str) -> List[str]:
    """`## Who may get in` of the system's page, a line each: the question "can I, can a person, how" is answered without opening the page. Bounded: a page is written by an agent."""
    try:
        text = (system.folder / CARD).read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return []
    lines = [line.strip() for line in sections_of(text).get(SECTIONS[0], "").splitlines() if line.strip()]
    shown = [line if len(line) <= WHO_CHARS else line[:WHO_CHARS - 1].rstrip() + "\u2026" for line in lines[:WHO_LINES]]
    return shown + ([say("kbsystems.who.more", count=len(lines) - WHO_LINES, card=card)] if len(lines) > WHO_LINES else [])


def records(root: Path, system: System, env: str = "") -> List[Dict[str, Any]]:
    """The servers of a system, or those of one environment, each with its services as a reader needs them: the address and the kind come from the connection."""
    listed, kinds = connections.listed(root), connections.types(root)
    more = connhosts.others(listed, kinds)
    return [shown_server(server, listed, kinds, more, status_said(server, system.servers)) for server in system.servers if not env or server.get("env") == env]


def shown_server(server: Dict[str, Any], listed: Dict[str, Dict[str, Any]], kinds: Dict[str, Dict[str, Any]], more: Dict[str, List[str]], status: str = "") -> Dict[str, Any]:
    return {"env": text_of(server.get("env")), "server": text_of(server.get("name")), "aliases": words(server.get("aliases")), "status": status, "os": text_of(server.get("os")), "level": text_of(server.get("level")),
            "services": [shown_service(server, service, listed, kinds, more) for service in dicts(server.get("services"))]}


def told(server: Dict[str, Any], stages: Optional[List[str]] = None) -> List[str]:
    """A server in one line, then a line per service. Lines, not nested records: an agent cuts a long answer (`| head -80`), and what stands last (PROD, who may get in) is what it then does not see."""
    out = [", ".join(part for part in (" ".join(word for word in (server["env"], server["server"], server["aliases"] and say("kbsystems.also", names=", ".join(server["aliases"]))) if word), server["status"], server["os"], server["level"] and f"level {server['level']}",
                                        say("kbsystems.deployed_by", stages=", ".join(stages)) if stages else "") if part)]  # `supported` alone reads as "this server is supported"
    for service in server["services"]:
        door = say("kbsystems.through", connections=", ".join(service["connections"])) if service["connections"] else service["agent"]
        out.append("- " + "; ".join(" ".join(part.split()) for part in (" ".join(word for word in (service["kind"], service.get("address", ""), service.get("other_hosts") and say("kbsystems.also", names=", ".join(service["other_hosts"]))) if word), text_of(service.get("instance")) and f"instance {text_of(service['instance'])}", text_of(service.get("version")), door, text_of(service.get("what"))) if part))
    return out


def listed_line(system: System, domains: List[str]) -> str:
    name = system.name if system.name.lower() != system.code.lower() else ""
    head = f"{system.code} {name}".strip() + (f": {system.what}" if system.what else "")
    where = " > ".join(system.environments()) or ("" if system.bad or system.facts.get("servers") else say("kbsystems.no_servers"))
    return "; ".join(part for part in (head, where, say("kbsystems.domains", domains=", ".join(domains)) if domains else "", say("kbsystems.broken", why=system.bad[0]) if system.bad else "") if part)


def stages_into(root: Path, folder: Optional[Path] = None) -> Tuple[Dict[str, List[str]], List[str]]:
    """({server in lower case: the stages that deploy to it}, the stages nobody wrote a server for, a text per pipeline). `folder`: the `systems/` that is asked, a `cicd/` beside it wins."""
    from . import kbcicd, kbstages  # kbcicd reads this file's systems

    beside = [folder.resolve().parent / kbcicd.FOLDER] if folder is not None else []
    pipes: Dict[str, Any] = {}
    for place in [place for place in beside if place.is_dir()] + kbcicd.folders(root):
        for pipe in kbcicd.load(place)[0]:
            pipes.setdefault(pipe.name, pipe)
    found = [pipe for _name, pipe in sorted(pipes.items())]
    return kbstages.deployed_by(found), [f"{pipe.name}: {', '.join(names)}" for pipe in found for names in [kbstages.not_known(pipe.stages())] if names]


def ask(root: Path, code: str = "", env: str = "", folder: Optional[Path] = None) -> Dict[str, Any]:
    """`harness kb system`."""
    if folder is not None:
        place = folder.resolve()
        if not place.is_dir():
            raise kbstd.KbError(say("kbsystems.no_folder", folder=folder))
        systems = by_code(load(place))
    else:
        systems = known(root)
    if not systems:
        raise kbstd.KbError(say("kbsystems.none"))
    wanted = env.strip().lower()
    if wanted and wanted not in ENVS:
        raise kbstd.KbError(say("kbsystems.no_env", env=env, known=", ".join(ENVS)))
    codes = ", ".join(systems[key].code for key in sorted(systems))
    if not code.strip():
        if wanted:
            raise kbstd.KbError(say("kbsystems.which", env=wanted, known=codes))
        used = domains_of(root)
        return {"systems": [listed_line(system, [domain for domain, _role in used.get(key, [])]) for key, system in sorted(systems.items())], "next": say("kbsystems.list.next")}
    system = systems.get(code.strip().lower())
    if system is None:
        called = servers_called(root, systems, code)  # a host name says its environment itself: `--env` adds nothing
        if called:
            listed, kinds = connections.listed(root), connections.types(root)
            more = connhosts.others(listed, kinds)
            found = list(dict.fromkeys(item.code for item, _server in called))
            return {"asked": code.strip(), "systems": found, "servers": [line for item, server in called for line in told({**shown_server(server, listed, kinds, more, status_said(server, item.servers)), "env": f"{item.code} {text_of(server.get('env'))}".strip()}, stages_into(root, folder)[0].get(text_of(server.get("name")).lower()))],
                    "next": say("kbsystems.called.next", code=found[0])}
        holds = [item for key, item in sorted(systems.items()) if code.strip().lower() in {repo.lower() for repo in repos_of(root).get(key, {})}]
        if holds:
            used = domains_of(root)
            return {"asked": code.strip(), "systems": [listed_line(item, [domain for domain, _role in used.get(item.code.lower(), [])]) for item in holds], "next": say("kbsystems.list.next")}
        raise kbstd.KbError(say("kbsystems.no_system", code=code, known=codes))
    stages, open_stages = stages_into(root, folder)
    shown = records(root, system, wanted)
    servers = [line for server in shown for line in told(server, stages.get(server["server"].lower()))]
    left = open_stages if any(server["server"].lower() not in stages for server in shown) else []
    choice = which([server for server in system.servers if not wanted or server.get("env") == wanted], stages)
    card = domainskills.shown_path(root, system.folder / CARD)
    if wanted and not servers:
        after = say("kbsystems.no_record", env=wanted, code=system.code, known=", ".join(system.environments()) or "-", card=card)
    else:
        after = say("kbsystems.next" if servers else "kbsystems.no_server", card=card)
    return {"system": system.code, "name": system.name, "what": system.what, "from": domainskills.shown_path(root, system.folder / FACTS), "card": card,
            "domains": [f"{domain} ({role})" if role else domain for domain, role in domains_of(root).get(system.code.lower(), [])],
            "repos": [say("kbsystems.repo_shared", repo=repo, others=", ".join(systems[one].code if one in systems else one for one in others)) if others else repo for repo, others in repos_of(root).get(system.code.lower(), {}).items()],
            **({"which_server": choice} if choice else {}),
            "servers": servers, **({"stages_not_known": [say("kbsystems.stages_not_known", stages="; ".join(left))]} if left else {}), "who_may_get_in": who(system, card), **({"problems": system.bad} if system.bad else {}), "next": after}


# --- the form ---------------------------------------------------------------------------------------


def values(value: Any) -> List[str]:
    """Every text in the facts, at any depth."""
    found: List[str] = []
    waiting = [value]
    while waiting:
        item = waiting.pop()
        if isinstance(item, str):
            found.append(item)
        elif isinstance(item, (dict, list)):
            waiting.extend(reversed(list(item.values() if isinstance(item, dict) else item)))
    return found


def keys_and_texts(record: Dict[str, Any], allowed: Tuple[str, ...], texts: Tuple[str, ...], where: str) -> List[str]:
    """A key the standard does not name, and a value that must be a text and is something else (a list or an object would hold keys of its own)."""
    errors = [say("kbsystems.unknown_key", key=key, where=where) for key in record if key not in allowed]
    errors += [say("kbsystems.not_text", field=key, where=where) for key in texts if record.get(key) is not None and not isinstance(record[key], str)]
    return errors


def missing(record: Dict[str, Any], names: Tuple[str, ...], where: str) -> List[str]:
    return [say("kbsystems.field", field=name, where=where) for name in names if record.get(name) is None or isinstance(record.get(name), str) and not record[name].strip()]


def check_connections(env: Any, aliases: List[str], where: str, listed: Dict[str, Dict[str, Any]], kinds: Dict[str, Dict[str, Any]], taken: Dict[str, str], system: str) -> Tuple[List[str], List[str]]:
    """`taken`: one for the whole folder, {alias: the service that names it}."""
    errors: List[str] = []
    warnings: List[str] = []
    first: Optional[Tuple[str, Dict[str, Any]]] = None
    for alias in aliases:
        if alias in taken:
            errors.append(say("kbsystems.connection_twice", alias=alias, where=where, other=taken[alias]))
            continue
        taken[alias] = f"{system}, {where}"
        item = listed.get(alias)
        if item is None:
            errors.append(say("kbsystems.connection_missing", alias=alias, where=where))
            continue
        if item.get("own"):
            warnings.append(say("kbsystems.connection_own", alias=alias, where=where))
        if env in ENVS and str(item.get("env")) != env:
            errors.append(say("kbsystems.connection_env", alias=alias, where=where, found=item.get("env") or "-", wanted=env))
        if first is None:
            first = (alias, item)
        elif item.get("type") != first[1].get("type"):
            errors.append(say("kbsystems.connection_type", alias=alias, where=where, found=item.get("type") or "-", other=first[0], wanted=first[1].get("type") or "-"))
        else:
            for name in ("host", "port"):
                mine, theirs = field(item, kinds, name), field(first[1], kinds, name)
                if mine.lower() != theirs.lower():
                    errors.append(say("kbsystems.connection_address", alias=alias, where=where, field=name, found=mine or "-", other=first[0], wanted=theirs or "-"))
    return errors, warnings


def check_service(env: Any, service: Dict[str, Any], where: str, listed: Dict[str, Dict[str, Any]], kinds: Dict[str, Dict[str, Any]], taken: Dict[str, str], system: str) -> Tuple[List[str], List[str]]:
    errors = keys_and_texts(service, SERVICE_KEYS, ("kind", "host", "what", "instance", "version"), where)
    warnings: List[str] = []
    version = service.get("version")
    if isinstance(version, str) and version.strip() and not LEFT.match(version.strip()) and not any(sign.isdigit() for sign in version):
        errors.append(say("kbsystems.service_version", where=where, found=version))  # the product alone says no version; the template's `<...>` has its own error
    entered, plain = "connections" in service, "kind" in service
    if entered == plain:
        errors.append(say("kbsystems.service_both" if entered else "kbsystems.service_neither", where=where))
    if entered:
        aliases = service["connections"]
        if not isinstance(aliases, list) or not aliases or len(words(aliases)) != len(aliases):
            errors.append(say("kbsystems.connections_list", where=where))
        errors += [say("kbsystems.written_twice", field=name, where=where) for name in ("host", "port") if name in service]
        found, told = check_connections(env, words(aliases), where, listed, kinds, taken, system)
        errors, warnings = errors + found, told
    else:
        if plain:
            errors += missing(service, ("kind", "what"), where)
        port = service.get("port")
        if "port" in service and (not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535):
            errors.append(say("kbsystems.port", where=where, found=json.dumps(port)))
        host, kind = text_of(service.get("host")), text_of(service.get("kind"))
        if host and not LEFT.match(host) and not HOST.match(host):
            errors.append(say("kbsystems.host", where=where))  # what was written is not shown: it may hold an account
        if kind and not LEFT.match(kind) and not HOST.match(kind):
            errors.append(say("kbsystems.kind_word", where=where))  # one word; not shown either, for the same reason
    return errors, warnings


def check_aliases(server: Dict[str, Any], where: str, hosts: Dict[str, Tuple[Any, str]]) -> List[str]:
    """`hosts`: one for the whole folder, {a name in lower case: (environment, name) of the server it leads to}. One name leads to one server; that server may stand in two systems."""
    env, name, given = server.get("env"), text_of(server.get("name")), server.get("aliases")
    if given is not None and (not isinstance(given, list) or not given or len(words(given)) != len(given)):
        return [say("kbsystems.aliases_list", where=where)]
    errors = []
    mine = {name.lower()} if name else set()
    for alias in words(given):
        if LEFT.match(alias.strip()):
            continue  # it has its own error
        if not HOST.match(alias):
            errors.append(say("kbsystems.alias_host", where=where))  # what was written is not shown: it may hold an account
        elif alias.lower() in mine:
            errors.append(say("kbsystems.alias_twice", alias=alias, where=where))
        mine.add(alias.lower())
    this = (env, name.lower())
    for item in sorted(mine):
        other = hosts.setdefault(item, this)
        if other != this and name:
            errors.append(say("kbsystems.alias_other", alias=item, where=where, other=f"{other[0]} {other[1]}"))
    return errors


def check_facts(facts: Dict[str, Any], folder_name: str, listed: Dict[str, Dict[str, Any]], kinds: Dict[str, Dict[str, Any]], taken: Dict[str, str], hosts: Dict[str, Tuple[Any, str]], system: str) -> Tuple[List[str], List[str]]:
    errors = keys_and_texts(facts, SYSTEM_KEYS, ("code", "name", "what", "updated", "generated_by"), FACTS)
    warnings: List[str] = []
    errors += missing(facts, ("schema_version", "code", "name", "what", "servers"), FACTS)
    version = facts.get("schema_version")
    if version is not None and (version != kbstd.SCHEMA_VERSION or isinstance(version, bool)):
        errors.append(say("kbsystems.version", found=json.dumps(version), wanted=kbstd.SCHEMA_VERSION))
    code = text_of(facts.get("code"))
    if code and not CODE.match(code):
        errors.append(say("kbsystems.code", code=code))
    if code and folder_name != code.lower():
        errors.append(say("kbsystems.folder", folder=folder_name, wanted=code.lower()))
    servers = facts.get("servers")
    if servers is not None and not isinstance(servers, list):
        errors.append(say("kbsystems.not_list", field="servers", where=FACTS))
    seen = set()
    for number, server in enumerate(servers if isinstance(servers, list) else [], 1):
        if not isinstance(server, dict):
            errors.append(say("kbsystems.not_record", where=say("kbsystems.at.server", number=number, named="")))
            continue
        env, name = server.get("env"), text_of(server.get("name"))
        label = " ".join(part for part in (text_of(env), name) if part)
        where = say("kbsystems.at.server", number=number, named=f" ({label})" if label else "")
        errors += keys_and_texts(server, SERVER_KEYS, ("name", "status", "os", "level", "evidence"), where)
        errors += missing(server, ("name", "level"), where)
        errors += check_aliases(server, where, hosts)
        if env not in ENVS:
            errors.append(say("kbsystems.env", where=where, found=json.dumps(env), known=", ".join(ENVS)))
        status = text_of(server.get("status"))
        if "status" in server and not LEFT.match(status) and status not in STATUS:
            errors.append(say("kbsystems.status", where=where, known=", ".join(STATUS)))
        level = text_of(server.get("level"))
        levels = tuple(item for item in kbstd.LEVELS if item != "unknown")
        if level and level not in levels:
            errors.append(say("kbsystems.level", where=where, found=level, levels=", ".join(levels)))
        if level in ("supported", "inferred") and not text_of(server.get("evidence")):
            errors.append(say("kbsystems.evidence", where=where, level=level))
        pointed = TASK_FILE.search(text_of(server.get("evidence")))
        if pointed:
            errors.append(say("kbsystems.evidence_path", where=where, found=pointed.group(0).rstrip(").,;:'\"")))
        if env in ENVS and name:
            if (env, name.lower()) in seen:
                errors.append(say("kbsystems.server_twice", where=where))
            seen.add((env, name.lower()))
        services = server.get("services")
        if not isinstance(services, list) or not services:
            errors.append(say("kbsystems.no_service", where=where))
            continue
        for at, service in enumerate(services, 1):
            inside = say("kbsystems.at.service", number=at, server=where)
            if not isinstance(service, dict):
                errors.append(say("kbsystems.not_record", where=inside))
                continue
            found, told = check_service(env, service, inside, listed, kinds, taken, system)
            errors, warnings = errors + found, warnings + told
    return errors, warnings


def sections_of(text: str) -> Dict[str, str]:
    """`## <heading>` -> the text under it, of a system's page."""
    found: Dict[str, str] = {}
    for part in re.split(r"^## ", text, flags=re.M)[1:]:
        heading, _, body = part.partition("\n")
        found[heading.strip()] = body.strip()
    return found


def check_card(card: Path) -> Tuple[List[str], List[str]]:
    if not card.is_file():
        return [say("kbsystems.file_missing", file=CARD)], []
    whole = card.read_text(encoding="utf-8-sig", errors="replace")
    warnings = [say("kbsystems.card_long", file=CARD, limit=CARD_LINES)] if len(whole.splitlines()) > CARD_LINES else []
    text = re.sub(r"```.*?```", "x", whole, flags=re.S)
    sections = sections_of(text)
    errors = [say("kbsystems.section_missing" if name not in sections else "kbsystems.section_empty", file=CARD, section=name) for name in SECTIONS if not sections.get(name)]
    left = LEFT_LINE.search(text)
    if left:
        errors.append(say("kbsystems.left", where=CARD, found=left.group(0).strip()))
    return errors, warnings


def check_system(system: System, listed: Dict[str, Dict[str, Any]], kinds: Dict[str, Dict[str, Any]], taken: Dict[str, str], hosts: Dict[str, Tuple[Any, str]]) -> Tuple[List[str], List[str]]:
    errors, warnings = list(system.bad), []
    if not system.bad:
        errors, warnings = check_facts(system.facts, system.folder.name, listed, kinds, taken, hosts, system.code)
        left = next((text.strip() for text in values(system.facts) if LEFT.match(text.strip())), "")
        if left:
            errors.append(say("kbsystems.left", where=FACTS, found=left))
    found, told = check_card(system.folder / CARD)
    errors, warnings = errors + found, warnings + told
    other = sorted(item.name for item in system.folder.iterdir() if item.name not in (FACTS, CARD) and not item.name.startswith("."))
    if other:  # nothing reads it, and it would be written back with the two files
        errors.append(say("kbsystems.other_file", found=", ".join(f"`{name[:60]}`" for name in other[:3]) + (" ..." if len(other) > 3 else ""), facts=FACTS, card=CARD))
    for name in (FACTS, CARD):
        path = system.folder / name
        if not path.is_file():
            continue
        # the texts of the facts too: in the file a backslash is written twice
        texts = [path.read_text(encoding="utf-8", errors="replace")] + (values(system.facts) if name == FACTS else [])
        hit = next((found for found in map(kbstd.LOCAL_PATH.search, texts) if found), None)
        if hit:
            errors.append(say("kb.local_path", file=name, found=hit.group(0)))
    return errors, warnings


def check_folder(root: Path, folder: Path) -> Dict[str, Any]:
    """`systems/` in the standard form? One result, shaped like a domain's."""
    systems = load(folder)
    listed, kinds = connections.listed(root), connections.types(root)
    taken: Dict[str, str] = {}
    hosts: Dict[str, Tuple[Any, str]] = {}
    errors: List[str] = []
    warnings: List[str] = []
    for system in systems:
        found, told = check_system(system, listed, kinds, taken, hosts)
        errors += [f"{system.code}: {text}" for text in found]
        warnings += [f"{system.code}: {text}" for text in told]
    return {"domain": FOLDER, "objects": len(systems), "errors": errors, "warnings": warnings}


def check(root: Path) -> List[Dict[str, Any]]:
    """For `kb check`: the `systems/` of every knowledge base that has one."""
    return [check_folder(root, folder) for folder in folders(root)]
