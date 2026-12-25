"""The other addresses of a connection's server (`other_hosts`): one server that answers to a server name and to a host name is one connection.

`host` is the address a call of the harness dials. `other_hosts` lists the names that reach the same server at the same port: a list, or one text with commas. The gate judges a call to any of them as a call
of that connection, and `harness connections find` finds the connection by them. Only the person writes them, in the list of connections: the gate never takes a name from the knowledge base, which an agent writes.

A name counts for every connection with the same type, environment, host and port, so it is written once for a server with several databases. A name never takes a call away from the connection whose own `host` it is,
and a name that two servers claim is nobody's: the call is refused as one to an address that is not listed. `problems` says so in words. Standard library only.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Set, Tuple

from .messages import text as say

FIELD = "other_hosts"
_NAME = re.compile(r"^[A-Za-z0-9_](?:[A-Za-z0-9._\\-]*[A-Za-z0-9_])?$")
_ADDRESS = re.compile(r"^[0-9.]+$")
Place = Tuple[str, str, str]  # type, host in lower case, port


def bare(text: Any) -> Tuple[str, str]:
    """(host, port) of an address as people write it (`tcp:sql01.example.local,1450`, `sql01:1450`); the port is "" when there is none."""
    value = re.sub(r"^(?:tcp|np|lpc|admin):", "", str(text or "").strip(), flags=re.IGNORECASE)
    found = re.match(r"^(.*?)\s*[,:]\s*0*(\d+)$", value)
    host, port = (found.group(1), found.group(2)) if found else (value, "")
    return host.strip().rstrip("."), port


def written(server: Dict[str, Any]) -> List[str]:
    value = server.get(FIELD)
    items = value if isinstance(value, list) else str(value or "").split(",")
    out: List[str] = []
    for item in items:
        text = str(item).strip()
        if not isinstance(value, list) and out and text.isdigit():  # `sql01,1450` inside one text: the comma of the port is not the comma of the list
            out[-1] += "," + text
        elif text:
            out.append(text)
    return out


def _value(server: Dict[str, Any], kind: Dict[str, Any], field: str) -> str:
    given = server.get(field)
    return str(given if given not in (None, "") else ((kind.get("fields") or {}).get(field) or {}).get("default", "") or "").strip()


def place(server: Dict[str, Any], kinds: Dict[str, Dict[str, Any]]) -> Place:
    """Where a connection dials; the host is "" for a type that has no `host`."""
    kind = kinds.get(str(server.get("type"))) or {}
    if "host" not in (kind.get("fields") or {}):
        return str(server.get("type") or ""), "", ""
    host, inside = bare(_value(server, kind, "host"))
    return str(server.get("type") or ""), host.lower(), _value(server, kind, "port").lstrip("0") or inside


def _claims(listed: Dict[str, Dict[str, Any]], kinds: Dict[str, Dict[str, Any]]) -> Tuple[Dict[str, Place], Dict[Place, List[str]], Dict[Tuple[Place, str], Dict[str, str]], List[Tuple[str, str]]]:
    """(where each connection dials, who dials each place, {(place, environment): {name in lower case: as written}}, [(connection, what is wrong with one name)])."""
    places = {alias: place(server, kinds) for alias, server in listed.items()}
    dialed: Dict[Place, List[str]] = {}
    for alias, at in places.items():
        if at[1]:
            dialed.setdefault(at, []).append(alias)
    names: Dict[Tuple[Place, str], Dict[str, str]] = {}
    wrong: List[Tuple[str, str]] = []
    for alias, server in listed.items():
        at = places[alias]
        if server.get(FIELD) in (None, "", []) or not at[1]:
            continue
        for item in written(server):
            host, port = bare(item)
            if not _NAME.match(host):
                wrong.append((alias, say("connhosts.name", name=item[:80])))
            elif port and port != at[2]:
                wrong.append((alias, say("connhosts.port", name=item[:80], port=at[2] or "-")))
            elif host.lower() != at[1]:
                names.setdefault((at, str(server.get("env") or "")), {}).setdefault(host.lower(), host)
    return places, dialed, names, wrong


def others(listed: Dict[str, Dict[str, Any]], kinds: Dict[str, Dict[str, Any]]) -> Dict[str, List[str]]:
    """{connection: the other addresses the gate takes for it}, only the connections that have some."""
    places, dialed, names, _wrong = _claims(listed, kinds)
    claimed: Dict[Place, Set[Tuple[Place, str]]] = {}
    for owner, found in names.items():
        for name in found:
            claimed.setdefault((owner[0][0], name, owner[0][2]), set()).add(owner)
    out: Dict[str, List[str]] = {}
    for alias, at in places.items():
        found = names.get((at, str(listed[alias].get("env") or "")), {})
        kept = [text for name, text in found.items() if (at[0], name, at[2]) not in dialed and len(claimed[(at[0], name, at[2])]) == 1]
        if kept:
            out[alias] = kept
    return out


def problems(listed: Dict[str, Dict[str, Any]], kinds: Dict[str, Dict[str, Any]]) -> List[Tuple[str, str]]:
    """[(connection, what is wrong)]: a name that cannot be read, one with another port, and one that would make two servers, or two environments, one."""
    places, dialed, names, wrong = _claims(listed, kinds)
    out = list(wrong)
    first: Dict[Place, Tuple[Place, str]] = {}
    for (at, env), found in names.items():
        alias = next(one for one, where in places.items() if where == at and str(listed[one].get("env") or "") == env and any(bare(item)[0].lower() in found for item in written(listed[one])))
        for name, text in found.items():
            target = (at[0], name, at[2])
            other = next((one for one in dialed.get(target, []) if str(listed[one].get("env") or "") != env), None)
            if other:
                out.append((alias, say("connhosts.env", name=text, other=other, env=str(listed[other].get("env") or "none").upper(), own=env.upper())))
            elif target in first and first[target] != (at, env):
                before = first[target]
                out.append((alias, say("connhosts.two", name=text, other=before[0][1], env=before[1].upper())))
            first.setdefault(target, (at, env))
    return out


def same(one: str, other: str) -> bool:
    """One name, or a name and the same name with its DNS domain behind it. Two full names of different domains are two hosts, and so are two addresses."""
    one, other = one.lower(), other.lower()
    if one == other:
        return True
    if _ADDRESS.match(one) or _ADDRESS.match(other) or ("." in one) == ("." in other):
        return False
    return one.split(".")[0] == other.split(".")[0]


def pattern(names: List[str]) -> str:
    """A pattern that fits any of the names, the longest first."""
    return "(?:" + "|".join(re.escape(name) for name in sorted(dict.fromkeys(names), key=len, reverse=True)) + ")"
