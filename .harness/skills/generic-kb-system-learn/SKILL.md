---
name: generic-kb-system-learn
description: 'Learn one business system into systems/ of the knowledge base: in each environment its server and the server aliases, operating system, services, ports and the connections into them, in a kb task; or change one that is learned. Use when the user asks to learn a system, to register its servers or to correct them ("learn the system ORDS", "add the server aliases of ORDS", "学 system ORDS"). Not for a question about a system (harness kb system), not for a pipeline (ado-release-learn). Keywords: system, server, alias, environment, operating system, port, service, connection.'
argument-hint: 'The code of the system'
type: workflow
specificTo: generic
task-kind: kb
---

# Learn a system into the knowledge base

`systems/<code>/` says where one business system runs: per environment its server, the services on it and the connections that enter them. The commands give the facts; your part is to read each server once, ask for what cannot be read, and write it down.

## When to Use This Skill

- "Learn the system ORDS", "register the servers of ORDS", "学 system ORDS": one system, in one task of kind `kb`.
- "Add the server aliases of ORDS", "the port of ORDS in QAT is wrong": a learned system, a part of it. See [Change a learned system](#change-a-learned-system).
- Only a question about a system: `harness kb system <code>`. A pipeline: `ado-release-learn`.

**Who starts it: offer.** Asked for by name or in words like those above: go on. The task itself (opening it, `REQ.md`, the approval of the plan, the write-back) goes as the skill `harness-my-task` says. `REQ.md` says which system to learn. Its "Done when" is the check of step 9, never that a server answers: one that cannot be read is asked about. Its "Not clear yet" stays empty unless the code itself is in doubt. What the reads show, what step 6 asks and what the user answers belong to the system's files: do not change `REQ.md` for them (a `REQ.md` changed after the user confirmed it needs the confirmation, and the approval of the plan, again). In `REQ.md` and `PLAN.md` write the real code, names and paths, never a `<...>` of this page: one that is left stops the plan.

## Learn a system

`<code>` is the system's code, `<kb>` the name of the knowledge base among the target repositories (`harness target list`: the one with `knowledge_base: true`), `<task folder>` is `.workspace/sandbox/tasks/<task>`, and `<systems>` is `<task folder>/DEV/<kb>/systems`.

1. **Is it learned already?** `harness kb system <code>` (any case). "No system ... is registered": go on. It shows the system: this task changes it. Read its two files where they are (`systems/<code in lower case>/` of the knowledge base); the plan reads its servers again, and you change only what differs. The user wants one part added or corrected, not the whole learned again: go on with [Change a learned system](#change-a-learned-system) instead.
2. **Find its doors.** `harness connections find <code> <env>`, once for each of `dev`, `ist`, `qat`, `prod`. An answer names at most five connections, with the call line of each, and may include other systems' connections of that environment: keep the ones whose name or label says this system. A doubtful one is named in the plan as doubtful; the user's word on the plan settles it, and you do not call through it before. Nothing found for any environment: `harness connections` lists them all. Connections of the same type with the same host and port (in their call lines) are one service.
3. **Write `PLAN.md`**: the system; per environment the connections you keep, and the doubtful ones; which servers you will read (one read-only query each) and where you have no way in; what step 6 will ask, after the reads. The user approves it.
4. **Start the files**, after the approval. Read the form first: `.harness/contracts/kb/systems.md` (the fields, an example). Not learned yet: copy `system.json` and `system.md` from `.harness/contracts/kb/templates/systems/` to `<systems>/<code in lower case>/`. Learned already: fetch the two files there (`harness task fetch --task <task> <kb>/systems/<code in lower case>`). In `system.json`, one server record for each server of an environment, with its services; a service lists its `connections`, and never repeats their host or port. Steps 5 and 6 give the rest.
5. **Read each server you can enter, once.** Through one SQL Server connection of the server: its call line as `harness connections find` gives it, with `-W` added (it cuts the padding of the columns) and nothing else added or taken out (no time limit of your own), and this statement:
   `SET NOCOUNT ON; SELECT CAST(SERVERPROPERTY('MachineName') AS nvarchar(128)) AS machine, CAST(SERVERPROPERTY('InstanceName') AS nvarchar(128)) AS instance, @@VERSION AS version`
   - `machine` is the server's `name`. The host the connection dials may be another name of it: leave that one out of `aliases`, the command knows it from the connection, as it knows the other addresses of the connection ("the same server is also" in the answer of `connections find`). `instance` is written only when it is not NULL.
   - `version` starts with the product (`Microsoft SQL Server 2019 ...`): the service's `version` is `SQL Server 2019`. Its last line ends in "on <operating system> ...": the `os` is what follows "on", up to the `<` and without a bare version number before it ("on Windows Server 2019 Standard 10.0 <X64> (Build 17763: )" gives `Windows Server 2019 Standard`).
   - The server record then has `level: verified`, and its `evidence` says what you ran through which connection (no path into the task folder: it does not stay, and `kb check` refuses one).
   - The call fails (no answer, no login) or the gate holds it: do not try again, do not wait for an approval. That server is one of step 6; its service keeps its `connections`.
   - A server with no SQL Server connection is not read: step 6.
6. **Ask the user once, for all that could not be read**, in one message:
   - per server you could not read: its name, its other names, its operating system, its services with their ports, and how a person gets in there;
   - with two servers in one environment: is one of them on its way out, or not in use yet? That one gets `status` (`retiring`, `coming`), and "Traps" says which replaces which;
   - on the servers you did read: other names people or code use for them, without a port. A name that people dial (the server name where the connection has the host name, or the other way round) is an address of the connection: ask the user to add it to that connection as `other_hosts`: a connection of the team in `company/tools/connections.json` of the knowledge base, their own under Settings, Connections on the board ("Other addresses of this server"). You do not change the connections. A name that is only said or written goes to `aliases`; other services the team uses there (a file share, a web site), with their ports;
   - the system's full name (its `name`), what it is for (`what`), and what the team does on it;
   - which domains use it, each in which role: `source`, `processing` or `target`.

   What the user says is `level: supported`, and `evidence` says who said it by role ("said by the person who runs it"), never by name. A service with no connection has `kind`, `port` and `what`. A server with a connection whose name nobody can say: `name` is the host the connection dials, `level: inferred`, `evidence` says so, and "Not known" has a line for it. What the user does not know goes to "Not known" of `system.md`, with what would settle it, and its field is left out (`kb check` refuses a `version` with no number); an environment with no connection that nobody can describe gets no server record and one line there.
7. **Write `system.md`**: `# <code>` and a few sentences of what the team does on it (what it is stands in `what`: not again); `## Who may get in`, per environment: may the agent enter at all or only a person, and the way a person gets in, with no list of connections (`system.json` holds them); `## Traps`; `## Not known`. "Nothing known." where there is nothing to say.
8. **Name it in the domains that use it.** For each: `harness task fetch --task <task> <kb>/domains/<d>/domain.yaml` (this one file, not the folder), then in it under `systems:`, when it is not there yet, add `- name: <code>` with the `role` the user gave and `level: supported`. A domain migrated from the old form may hold an open question `system-<name>` ("The form before the standard named the system ..."): when that name is this system, take the question out, it is answered.
9. **Check it as a reader, after your last change to a file.** `harness kb check --path <systems>`, until it has no error. Errors of other files that were there before this task are not yours: name them to the user, do not repair them. `harness kb check --path <task folder>/DEV/<kb>/domains/<d>` for each domain you changed: the folder holds one file, so what it says is missing there is expected; an error about `systems:` or about reading `domain.yaml` is yours. Then `harness kb system <code> --path <systems>`: does each environment show the server, the services and the right connections? Its `domains` and `repos` still come from the knowledge base as it is, not from your `DEV/`. `stages_not_known` there: go on with step 10 and name those stages to the user.
10. **Tell the user** in a few lines: which servers are `verified` and which are only said, what is not known, which domains now name the system, and the stages whose server is not known (a pipeline learned before its system has none: the skill `ado-release-learn` finds them, see "A learned pipeline without servers" there). Then hand over as `harness-my-task` says (`harness task diff`, `harness task promote --dry-run`; the write-back waits for the user). A check or a dry run made before a later change does not count: run it again.

## Change a learned system

For a part of a learned system: the aliases, a port, a new connection, a server that is replaced (`status`), who may get in. Still a task of kind `kb`; no server is read again for a fact that is not on it.

1. `harness kb system <code>` shows what is there. Fetch the two files into `DEV/` (`harness task fetch --task <task> <kb>/systems/<code in lower case>`) and change only the fields asked for; every other line stays as it is.
2. **Look first, then ask.** The connections: `harness connections find <code> <env>` for each environment; a host that is not the server's `name` is another name of it. What they do not say, ask the user once, in one message, for all environments. For aliases: "which other host names lead to each server?", with the server names you have. A name people dial goes to the connection, by the user's hand, as in step 6 above; the rest are aliases. An answer like `ords-dev,1450` is the alias `ords-dev` and the port 1450: the port is compared with the one the service or its connection has, and a difference is asked about, not written over.
3. `level` and `evidence` of the server stay when only aliases are added: they are about the server's own record. A correction of `name`, `os` or a service takes the `level` and `evidence` of where the new value is from.
4. "No other name" is an answer: leave `aliases` out. "I do not know" goes to "Not known" of `system.md`.
5. Then steps 9 and 10 above. For an alias also `harness kb system <alias> --path <systems>`: it names this system and the right environment.

A record without `aliases` stays valid: nothing has to be changed because the field exists.

## Gotchas

- **Structure, not state.** Never write whether a job is on, a schedule, a last run, a build number, how full a disk is. Those are read live.
- **Never an account's name, a password, a key.** "Who may get in" says the way. `system.json` has no field for any of them, and `kb check` refuses a field the form does not name.
- **The server's name is what the server says**, not the host a connection dials: that may be an alias. An alias is a name only: `ords-dev,1450` is written `ords-dev`.
- **One call per server** (two SQL Server services of one server on different ports: one call each). Do not list its databases, logins or linked servers: this version does not record them.
- **No way in means ask, not try.** Where there is no connection, do not look for another way to reach the server.
- **Do not write a script** to read the connections or fill the files: the commands give the facts, you write the lines.
