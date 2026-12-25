# The systems and their servers: `systems/`, v0

The domains say what the code does; `cicd/` says how it gets to each environment; `systems/` says where it runs: each business system, and in each environment its server, the server's operating system, the services on it, and the connections the agent enters by. A system usually serves several domains and a domain may use two systems, so `systems/` stands beside `domains/` and `cicd/`. The code is `.harness/engine/core/kbsystems.py`; `harness kb check` checks the form, `harness kb system` answers from it.

**It holds what is true now, and only the structure.** Which server, which service, which port: yes. Whether a job is enabled, when it last ran, how full a disk is, the build of the last patch: no. Read those live, through the connection. No account, no password, no key, no connection string.

This is v0: the form may still change after the first real system is learned.

## Layout

```
<knowledge base>/systems/
  <code>/                the system's code in lower case: one folder per business system
    system.json          the facts: what the system is, and one record per server
    system.md            what explains, at most 60 lines: what it is · Who may get in · Traps · Not known
```

There is no index file. The systems are few, and `harness kb system` lists them from the folders. A system's folder holds these two files and nothing else: another file there is an error of the check.

## A system, a server, a service, a connection

- A **system** is a business system, known by its code (`ORDS`).
- In each environment it has one **server** or more: a machine with a name and an operating system.
- On a server run **services**: a SQL Server instance on a port, a file share, a web site.
- A **connection** (`company/tools/connections.json`) is the agent's way in to one service on one server. A service can have several connections (one per database, for one). A service with no connection is one the agent cannot enter.

So a connection named `ords-dev` stands for neither the system nor the server: it is one door. What the door leads to is written here.

## Reading it: stop as soon as you know enough

1. `harness kb domain <domain>`: the systems of a domain, a line each, with the servers and connections of each environment. A domain that names none says so.
2. `harness kb system`: every system, a line each.
3. `harness kb system <code>`: one system: for each environment the server, its operating system and its level, under it a line per service with its address and connections; and who may get in (that section of `system.md`, repeated). `--env ist`: one environment only.
4. `harness kb system <host name>`: which system and environment a server name belongs to, by its own name, an alias or an address of one of its connections, as it stands in code or a connection string (`ords-dev,1450`, `ORDSDEV01\INST`; in a shell, in quotes).
5. `systems/<code>/system.md`: the traps, and what is not known.
6. `harness connections find <alias>`: the call line of a connection.

Do not open `system.json` to find an address: a service that has a connection does not repeat its host and port. The command joins the two.

## `system.json`

```json
{"schema_version": 1, "code": "ORDS", "name": "Orders platform", "what": "holds the orders databases and runs their nightly loads",
 "servers": [
  {"env": "dev", "name": "ORDSDEV01", "aliases": ["ords-dev", "ordsdev01.corp.example"], "os": "Windows Server 2019 Standard", "level": "verified", "evidence": "SERVERPROPERTY and @@VERSION through ords-dev",
   "services": [
    {"connections": ["ords-dev", "ords-dev-stage"], "version": "SQL Server 2019", "what": "the orders databases and the agent jobs that load them"},
    {"connections": ["ords-dev-files"], "what": "the folders that incoming files land in"},
    {"kind": "iis", "port": 443, "what": "the orders web API; the team does not change it"}]},
  {"env": "prod", "name": "ORDSPRD01", "level": "supported", "evidence": "said by the person who runs it",
   "services": [{"kind": "sqlserver", "port": 1450, "what": "the orders databases and the agent jobs that load them"}]}]}
```

**The fields are closed.** A key this page does not name is an error of `harness kb check`, wherever it stands. That is how an account or a password stays out: there is no field for one.

| Field | Rule |
| --- | --- |
| `schema_version` | Required: `1` |
| `code` | Required. The code people call the system by, as they write it. Letters, digits, `-` and `_`. The folder is its lower case |
| `name` | Required. The full name |
| `what` | Required. One sentence: what the system is for |
| `servers[]` | Required; may be empty for a system the team only names (another team runs it) |
| `updated`, `generated_by` | Optional, as in `domain.yaml` |

A server:

| Field | Rule |
| --- | --- |
| `env` | Required: `dev`, `ist`, `qat` or `prod`. Two servers of one environment are two records |
| `name` | Required. The machine's own name, as the server says it. It may differ from the host a connection dials (an alias, a full name) |
| `aliases[]` | What else people and code call this server: a short name or a DNS alias (`ords-dev`), the name with its domain (`ordsdev01.corp.example`). The name alone: a port stands with the service or its connection (`ords-dev,1450` is the alias `ords-dev`). The addresses of its connections need no entry, neither the `host` nor the `other_hosts` ([connections.md](../toolpack/connections.md#one-server-several-addresses)): the command knows them. An address a call should be able to dial belongs there, not here: an alias opens nothing. A name leads to one server only. Left out when there is none |
| `status` | `coming`: built, not in use yet. `retiring`: another server takes its place. Left out for a server that is in use. With an old and a new server in one environment, one of the two has it: the answers then say which one the environment means, and "Traps" says which replaces which |
| `os` | The operating system without its build: `Windows Server 2019 Standard`. Left out when not known |
| `services[]` | Required, at least one |
| `level` | Required: a level of [the standard](README.md). `verified`: read on the server through a connection. `supported`: said by a person, or read elsewhere, not on the server |
| `evidence` | What it was read from, or who said it (a role, never a name). Required with `supported` and `inferred`. Never a path into a task's folder (`RUNS/...`): that folder does not stay, and the check refuses it |

A service is written in one of two ways:

| Field | Rule |
| --- | --- |
| `connections[]` | The aliases of the connections that enter this service. Then `kind`, `host` and `port` are not written: the connections have them (a network drive is shown as `share`, the word for a folder with no connection too). Every connection must be listed in the connections, be of the server's environment, and be of the same type as the others of the service; where the type has `host` and `port`, they must be the same too |
| `kind` | For a service with no connection, required: one word for what it is (`sqlserver`, `iis`, `sftp`, `share`). Any word, but one: letters, digits, `.`, `_`, `-`; the rest goes under `what` |
| `host`, `port` | Only with `kind`. `host` when it is not the server's name: the name or the address alone, with no account, port or path; `port` a number |
| `what` | One sentence: what the system uses the service for. Required with `kind` |
| `instance` | The instance's name, when it is not the default one |
| `version` | The product and its main version (`SQL Server 2019`), not the build. A version with no number is an error: where nobody read it or said it, the field is left out |

## `system.md`

`# <code>`, a few sentences of what the team does on the system (what it is stands under `what` of `system.json` and is not said again), then `## Who may get in`, `## Traps`, `## Not known`. An empty section and a `<...>` left from the template are errors (in `system.json`, a value that is still `<...>` as a whole; in `system.md`, a line that is only `<...>`): write "Nothing known." where there is nothing to say.

- **Who may get in**: the rule of each environment: whether the agent may enter at all or only a person, and how a person gets in. Say the way (a test account, an account asked for per incident), never the account's name. No list of the connections: `system.json` holds them, and `harness kb system <code>` shows them beside this section.
- **Not known**: what nobody could read or say, with what would settle it. An environment with no record in `system.json` is named here.

## The link to the domains

A domain names its systems in `domain.yaml`:

```yaml
systems:
  - name: ORDS
    role: processing        # source | processing | target
    level: verified
```

`name` is the code, in any case. A name with no folder under `systems/` is an error of `harness kb check`: learn the system, or take the name out. `system.json` does not list domains: `harness kb system <code>` works out which domains name it.

## The link to `cicd/`

A stage of a pipeline names the servers it deploys to: `servers` in [`pipeline.json`](cicd.md#pipelinejson), each by its `name` here. It is written there and nowhere else: a stage and an environment share only a name, and not always the same one (`PRD`, `prod`; `IST` for the old server, `IST Next` for the new one). `harness kb system <code>` works out which stages deploy to each server, and names the stages nobody wrote a server for. So a server that gets another `name` here is renamed in the stages too: `harness kb check` names them.

## The link to the repositories

None is written. `harness kb system <code>` works the repositories out from the `sources` of the domains that name the system, and `harness kb system <repository>` the other way round. Where a domain names two systems and no other domain tells whose a repository is, the answer says that it is not certain.

## Writing it

In a task of kind `kb`, like the domains; the skill `generic-kb-system-learn` goes through it. Copy the two files of `.harness/contracts/kb/templates/systems/` to `<task>/DEV/<knowledge base>/systems/<code>/` and fill them in. `harness kb check --path <task>/DEV/<knowledge base>/systems` names what is open.
