# Knowledge base standard, v1

The form every domain of a knowledge base takes, so that code can check it and find what went stale, and an agent can load only what a task needs. `harness kb check` checks it; `harness kb stale --domain <d>` finds the cards whose source changed. The code is `.harness/engine/core/kbstd.py`.

**The test of every rule here**: reading the knowledge must cost less than reading the code it describes, and give a better answer. A card longer than the code, a list kept in three places, a fact with no source: each breaks that.

## Layout

```
<knowledge base>/
  README.md                  the map: the domains (a table `| Domain | What it does | Entry points | Status |`, which `kb status` reads), shared/, the glossary
  glossary.md                one English term per business term (generic-kb-translate uses it)
  company/                   the company's own content, not for one domain: company.json, standards/, skills/, instructions/, tools/ (`packs.json` names the factory tool packs it turns on; `connections.json`; `computer.json`, the recipe for each colleague's computer; `packs/<name>/` for packs it wrote, never named like a factory pack) (`harness company`; 03 Configure). Skills are read where they are kept, not copied to `.github/skills/` (`.github/instructions/skills.instructions.md`): `<prefix>-<name>` is a company SOP in `company/skills/`; a pack's skills keep the pack's name (`<pack>-<name>`) in the pack
  shared/                    what several domains use (a framework, shared tables), written once
  cicd/                      how the code gets to each environment, one folder per pipeline: [cicd.md](cicd.md)
  systems/                   where it runs, one folder per business system: the server of each environment, its services and connections: [systems.md](systems.md)
  domains/<domain>/
    domain.yaml              who the domain is (below). It lists no objects
    architecture.md          read first by every task of the domain (below)
    objects/index.jsonl      one line per object (below)
    objects/<type>.md        the cards: one `## <id>` section per object; one file per type (sp.md, jobs.md ...)
    discovery/               inputs, not facts: research notes kept as they came, the reviewed inventory, learn-plan.md
    skills/                  the skills of the domain (see skills.instructions.md)
```

## Ids and levels

- **Id**: `<type>:<name as the system names it>`, for example `sp:Db.dbo.usp_load_orders`, `job:Daily_Load`, `job:Daily Load`, `table:Db.dbo.Orders`. The name may hold spaces (a job is often named so), not at its start or end, and no tab or line break. Stable: the same object keeps its id across updates. Every file names an object by its id.
- **Level** (one set, everywhere): `verified` (read in the current code or a run, by the agent or a person) · `supported` (several sources agree, not checked in the target environment) · `inferred` (reasoned from evidence; the card gives the reasoning) · `unknown` (no evidence; never filled in) · `conflict` (sources disagree; the card says which).

## domain.yaml

```yaml
schema_version: 1
domain: <folder name>
description: <one or two sentences: what the domain does, end to end>
updated: <YYYY-MM-DD>
generated_by: <skill and harness version, or a name>
sources:                      # where it was learned: one per repository, with the commit
  - repo: <repository folder name>
    branch: main
    commit: <sha>
entry_points: [<id>, ...]     # where work starts: jobs, schedules, interfaces
boundaries:                   # where the knowledge stops on purpose
  - name: <short name>
    note: <what is beyond it, and why it is not learned>
shared: [<file under shared/>, ...]
excluded:                     # left out on purpose
  - name: <id or name>
    note: <why>
systems:                      # optional; each name is the code of a system registered in systems/ ([systems.md](systems.md)): `harness kb check` reports another as an error
  - name: <system code>
    role: source | processing | target
    level: <level>
files:                        # name -> path in the domain folder
  architecture: architecture.md
open_questions:               # what is not known now (below)
  - id: <short id>
    object: <id>              # when it is about one object; `harness kb show` then gives it with the card
    level: unknown | conflict
    note: <what is not known, and why it matters>
    how: <what would settle it: one read-only command or query a person can run as it is, and in which environment>
```

Objects are not listed here (no `included_objects`, `core_objects`): they are in the index, once.

**`open_questions` holds what the code cannot tell**: code that is in no repository (`harness kb gaps` gives the `git show` when git had it once), a value known only at run time, sources that disagree, a decision only a person can make. An agent adds one when it meets such a gap, and asks at its next stop, never in the middle of work.

- One entry per object and gap: ten dynamic statements in one procedure are one question. `id`, `level` and `note` always; `object` and `how` when there are any.
- **An answer ends the question**: it goes into the card, or into `architecture.md`, and the entry is taken out. Nothing is kept as "answered"; git has it.
- A question a person refused stays, with one more key, `declined: <why>`: it is not asked again and not counted.
- Put `note`, `how` and `declined` in single quotes, each on one line (a quote inside it twice: `''`). Without them the rest of the line after ` #` is lost as a comment, and a text in `[...]` becomes a list.
- Never ask for a password or a whole table of personal data.

## objects/index.jsonl

One JSON object per line, sorted by id. To read one object, `harness kb show <id or name>`: the line, its card and whether the source changed, without reading a whole file. Written by scripts; a person or an agent edits the cards, not this file by hand.

```json
{"id": "sp:Db.dbo.usp_load_orders", "type": "stored-procedure", "name": "dbo.usp_load_orders", "repo": "repo_a", "sources": [{"path": "db/dbo/Stored Procedures/dbo.usp_load_orders.sql", "sha": "3f1c0a9"}], "card": "objects/sp.md#sp:Db.dbo.usp_load_orders", "level": "verified", "classification": "core"}
```

| Field | Rule |
| --- | --- |
| `id`, `type`, `card`, `level` | Required |
| `repo` + `sources[].path` | The repository folder name and the path inside it. Never a path of one computer (`C:\Users\...`, `/Users/...`): `kb check` refuses it |
| `sources[].sha` | The git blob of that file when the card was written (`git ls-tree`). `kb stale` compares it with the base branch now |
| `card` | `objects/<type>.md#<id>`: the file and the `## <id>` heading. Without the anchor an agent reads the whole file |
| `lines` | Optional, written by `kb index`: `[first, last]`, the lines of the object's code in its source when the card was written. A card may have one line per 10 of them, when that is more than 120 |
| `source_missing` | An object that runs (seen in production, or used by other code) but whose source is in no repository: `{"seen_in": "<where it was seen: a production list of <date>, the uses in the map>", "last_in_git": "<repo>/<path>@<commit>, if git had it once"}`, `level: unknown`, `sources: []`. Its card says what is known and that the code is missing. `harness kb gaps` finds such objects |
| `family` lines | Many objects made from one pattern (`dbo.usp_run_rule_<n>`) are one line: `"type": "family"`, `"pattern"`, `"member_type"`, `"members"` (how many). Do not list the members |

## architecture.md

Fixed sections, in this order, at most 300 lines: **Purpose** (what goes in, what comes out) · **Flows** (one per flow: entry point → steps → output, with ids) · **Key data** (the tables and files that matter, with ids) · **Where to start** (for each kind of task, RCA, new feature, change, test: which cards and which code first) · **Traps** (what an agent or a new colleague gets wrong) · **Limits** (where the knowledge stops and why, what the code cannot tell; no counts: `harness kb status` has the cards by level and the open questions).

## What does not go in

- **What happened on one day**: a run, a failure, one RCA after another, who answered what. The knowledge base says what is true now. What an RCA found that stays true (a trap, a rule) goes to the card or to Traps of `architecture.md`.
- **The state of an environment** (is a job enabled, its schedule there, the rows of a rule table). Its structure (servers, services, connections) is in [`systems/`](systems.md); its state is not in the knowledge base: a task reads it live through a connection, and where the agent has none (QAT, PROD) it asks the user; either way the answer stays in the task's own files.

A knowledge base from before may still hold `environment.md`, `requests.md`, `exam.md` or `tasks/` in a domain. Nothing reads them; `kb check` warns while a `requests.md` has rows without an answer.

## A card

```markdown
## sp:Db.dbo.usp_load_orders

- What: <one line>
- Reads: <ids> · Writes: <ids> · Called by: <ids> · Calls: <ids>
- Level: verified (read in repo_a at <commit of the base branch>)

<the logic: the rules, the conditions, the edge cases the code shows, each with the lines it is in (L120-L145); not a copy of the code>

Traps: <what goes wrong>
```

- **The relations line is the map's**, not the model's: `Reads` and `Writes` are the map's uses of those kinds, `Calls` all its other uses of the object (`calls`, `runs`, `uses` ...), `Called by` what uses it. Ids, comma separated, `none` for none. `harness kb cardcheck --path <domain>` checks every card against the map: a use the map does not have, or one left out, is an error; a caller left out is a warning (an object used everywhere need not list them all). A use the code shows but the map misses is a fault of the toolkit: fix the toolkit, do not add it by hand.
- **Rules cite their lines**: `L120` or `L120-L145`, line numbers of the source file on the base branch. `kb cardcheck` checks that they fall inside the object's code; a card of 400 lines of code or more that cites none is an error (50 or more: a warning). A cited line lets a person, a reviewer or the next agent check a rule in one look.
- **Interface first**: what goes in (parameters, the tables it reads), what comes out, what it changes, whether running it twice is safe, what it does on an error. What the code does not show is written as not known, not guessed.
