"""Which server each stage of a pipeline deploys to: the link between `cicd/` and `systems/` of the knowledge base.

A stage and an environment share only a name, and not always the same one: after a move, the stage `IST` may deploy to the old server and `IST Next` to the new one. So a stage in
`pipeline.json` names its `servers` (each as `name` has it in a `system.json`), and the environment, the system and the connections come from there. A stage without the field is
not known, and every answer says so: nothing here works a server out of a stage's name. `servers: []` is a stage that deploys to none.

`ado release-skeleton` asks `Places.named_in` which registered servers the settings of a stage name. Nothing here reaches a server or starts a program.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import connections, connhosts, kbsystems, messages

KEYS = ("servers", "servers_from", "servers_check")  # the fields of a stage this file knows
WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, **values)


def servers_of(stage: Dict[str, Any]) -> Optional[List[str]]:
    """The servers a stage names; [] when it deploys to none; None when nobody wrote it, or wrote it in a form that cannot be read (`kb check` says so)."""
    given = stage.get("servers")
    return kbsystems.words(given) if isinstance(given, list) and len(kbsystems.words(given)) == len(given) else None


def not_known(stages: List[Dict[str, Any]]) -> List[str]:
    return [str(stage.get("name")) for stage in stages if servers_of(stage) is None]


class Places:
    """The registered servers by their name. `beside`: a `systems/` folder in a task's DEV/, whose systems win over those of the knowledge base."""

    def __init__(self, root: Path, beside: Optional[Path] = None) -> None:
        self.root = root
        self.systems = {**kbsystems.known(root), **(kbsystems.by_code(kbsystems.load(beside)) if beside is not None and beside.is_dir() else {})}
        self.found: Dict[str, List[Tuple[kbsystems.System, Dict[str, Any]]]] = {}
        for _code, system in sorted(self.systems.items()):
            for server in system.servers:
                name = kbsystems.text_of(server.get("name"))
                if name:
                    self.found.setdefault(name.lower(), []).append((system, server))
        self.hosts: Dict[str, str] = {}

    def status(self, name: str) -> str:
        return next((said for system, server in self.found.get(name.lower(), []) for said in [kbsystems.status_said(server, system.servers)] if said), "")

    def short(self, name: str) -> str:
        """For a line that holds several: the name, and whether the server is in use where another of its environment is not."""
        return f"{name} [{self.status(name)}]" if self.status(name) else name

    def whole(self, name: str) -> str:
        """The name with its environment and its system: what the next question needs."""
        there = self.found.get(name.lower())
        if not there:
            return say("kbstages.unregistered", server=name)
        where = ", ".join(dict.fromkeys(f"{kbsystems.text_of(server.get('env'))} {system.code}".strip() for system, server in there))
        return say("kbstages.server", server=name, where=where) + (f", {self.status(name)}" if self.status(name) else "")

    def said(self, stage: Dict[str, Any]) -> str:
        """`IST Next: ORDSIST02`, for a line that lists the stages."""
        servers = servers_of(stage)
        return f"{stage.get('name')}: " + (say("kbstages.not_known") if servers is None else ", ".join(map(self.short, servers)) or say("kbstages.none"))

    def names(self) -> Dict[str, str]:
        """{a host name in lower case: the server it leads to}: its own name, its aliases, what its connections dial and their other addresses, and of a full name that looks like a machine's the first part."""
        if not self.hosts:
            listed, kinds = connections.listed(self.root), connections.types(self.root)
            more = connhosts.others(listed, kinds)
            called = [(host, kbsystems.text_of(server.get("name"))) for there in self.found.values() for _system, server in there for host in kbsystems.names_of(server, listed, kinds, more)]
            self.hosts = {host: name for host, name in reversed(called)}
            for host, name in called:
                first = host.split(".")[0]
                if first != host and not kbsystems.ADDRESS.match(host) and re.search(r"[0-9-]", first):  # `api.example.com` does not make every `api` a server
                    self.hosts.setdefault(first, name)
        return self.hosts

    def named_in(self, text: str) -> List[str]:
        """The registered servers a text names (`Data Source=ordsist02.example.com,1450`), by whatever name: only these come out of it, nothing else of the text."""
        names, found = self.names(), []
        for word in WORD.findall(text):
            word = word.rstrip(".-").lower()
            found.append(names.get(word) or (names.get(word.split(".")[0]) if word.count(".") > 1 and not kbsystems.ADDRESS.match(word) else None))
        return list(dict.fromkeys(name for name in found if name))


def deployed_by(pipes: List[Any]) -> Dict[str, List[str]]:
    """{a server's name in lower case: ["shop-release IST Next"]}, from the stages of every pipeline."""
    out: Dict[str, List[str]] = {}
    for pipe in pipes:
        for stage in pipe.stages():
            for name in servers_of(stage) or []:
                out.setdefault(name.lower(), []).append(f"{pipe.name} {stage.get('name')}")
    return out


def check(pipe: Any, places: Places) -> Tuple[List[str], List[str]]:
    """The form of `servers` in the stages of one pipeline."""
    errors: List[str] = []
    for stage in pipe.stages():
        name, servers = stage.get("name"), servers_of(stage)
        if "servers" in stage and servers is None:
            errors.append(say("kbstages.list", stage=name))
        for server in servers or []:
            if server.lower() not in places.found:
                other = places.names().get(server.lower())
                errors.append(say("kbstages.alias", stage=name, server=server, name=other) if other else say("kbstages.no_server", stage=name, server=server))
        if servers and not kbsystems.text_of(stage.get("servers_from")):
            errors.append(say("kbstages.from", stage=name))
        if stage.get("servers_check"):
            errors.append(say("kbstages.check", stage=name, why=stage["servers_check"]))
    left = [str(stage.get("name")) for stage in pipe.stages() if "servers" not in stage]
    return errors, [say("kbstages.left", stages=", ".join(left))] if left and places.found else []
