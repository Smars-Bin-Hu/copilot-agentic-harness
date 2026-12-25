# How the code gets to each environment: `cicd/`, v1

The domains say what the code does; `cicd/` says how it gets to DEV, IST, QAT and PROD. A pipeline usually deploys every domain at once, so it belongs to none: `cicd/` stands beside `domains/`. The code is `.harness/engine/core/kbcicd.py`; `harness kb check` checks the form, `harness kb cicd` answers from it.

**It holds what is true now.** No release history, no list of failed runs: read those live from the CI system. No value of a variable, no secret, no script text.

## Layout

```
<knowledge base>/cicd/
  index.jsonl            one line per pipeline: read this first
  shared.jsonl           one line per task group or variable group that pipelines use
  <pipeline>/
    pipeline.md          what explains, at most 60 lines: what it is · When you change something · Traps · Not known
    pipeline.json        the facts: artifacts, stages, how the stages differ, names of variables
    steps.jsonl          one line per step
  _snapshots/            for the programs only: per pipeline the revision and one mark per step. Never read them: they are large and say nothing to a reader
```

Markdown only explains. Whatever has fields is JSON, and a fact is written once.

## Reading it: stop as soon as you know enough

1. `harness kb cicd`: the pipelines, a line each.
2. `<pipeline>/pipeline.md`: how it works and what to change.
3. `harness kb cicd <pipeline>`: its stages, and its steps with a sentence each. `<pipeline>` is the folder, or the definition's name or number. `--stage PRD`: what runs there, with the step numbers of that stage.
4. `harness kb cicd <pipeline> --step 6`: one step whole, and what it deploys, by domain.
5. The script or the object card it names.

From the code: `harness kb cicd <object id or <repository>/<path>>` says which step carries it, to which stages. Do not read `steps.jsonl` whole: it is longer than the same facts in a table; it is made for one line at a time.

## The link to the code and the domains

A step names **paths**; a domain's `objects/index.jsonl` names the path of each object. The program joins the two when asked. So a card never lists objects or domains, and a new table under a path that is there needs no change.

- `<repository>/<path>`: a registered target repository. `*` stays inside one folder, `**` goes through all; a path that ends in `/` is all below it.
- At most three `**` and six `*` in a path.
- A repository that the definition names and that is not registered is a warning: its files cannot be looked at. Any other first part is an error.
- `<artifact>/<file>`: a file a build made. Which folders it is built from stands once, in `packs` of that artifact in `pipeline.json`.

## `index.jsonl`

```json
{"pipeline": "orders-release", "what": "deploys the orders database and its agent jobs", "kind": "classic release", "definition": 7, "revision": 14, "repos": ["orders-db", "deploy-framework"], "stages": ["DEV", "IST", "QAT", "PRD"], "card": "orders-release/pipeline.md"}
```

## `shared.jsonl`

```json
{"id": "taskgroup:deploy-dacpac", "what": "publishes a dacpac, then runs a script of grants", "used_by": ["orders-release"]}
```

`what` is required. The program writes `used_by`.

## `pipeline.md`

`# <pipeline>`, a few sentences of what it deploys and how, then `## When you change something`, `## Traps`, `## Not known`. An empty section and a `<...>` left from the template are errors: write "Nothing known." where there is nothing to say.

## `pipeline.json`

```json
{"name": "orders-release", "definition": 7, "revision": 14,
 "artifacts": [{"alias": "_orders", "built_by": "orders-build", "packs": [{"file": "drop/Orders.dacpac", "from": ["orders-db/Orders/**"]}], "level": "verified"}, {"alias": "_framework", "repo": "deploy-framework"}],
 "stages": [{"name": "DEV", "starts": "when a release starts", "servers": ["ORDSDEV01"], "servers_from": "variable SqlServer", "steps": "own"}, {"name": "PRD", "starts": "after DEV", "approval": "Release Owner", "servers": ["ORDSPRD01"], "servers_from": "said by the person who runs it", "steps": "as DEV", "differs": [{"n": "4", "step": "Back up", "is": "added"}]}],
 "uses": ["taskgroup:deploy-dacpac"], "variables": ["SqlServer"], "secrets": ["Key"]}
```

You write `packs`, `level`, `evidence` and, when the repository is registered under another name, `repo`; and `servers` with `servers_from` of a stage where the program did not find it. Everything else in this file is the program's: a rerun writes it again.

| Field | What it holds |
| --- | --- |
| `name`, `definition`, `revision` | Which definition, as it was when it was learned. The folder keeps its name when the definition gets another |
| `artifacts[]` | `alias`; `repo` (files straight from a repository: its registered name), `built_by` (a build) or `source` (anything else, such as a package feed); `packs`: `[{"file": "drop/Orders.dacpac", "from": ["orders-db/Orders/**"]}]`, which folders a built file comes from; `level`, `evidence`; `check`, written by the program when the artifact is from another build or repository now |
| `stages[]` | `name`, `starts`, `approval` (who, when somebody must), `steps`: `own`, `same as <stage>` or `as <stage>` with `differs`: `[{"n": "4", "step": "...", "is": "added"}]`; `is` is `added`, `gone`, `on`, `off` or `changed`; `n` is the number in this stage (for `gone`: in the other), `of` the number in the other stage when it is not the same; `job` when the stage has several; `what` says what changed |
| `stages[].servers` | The servers the stage deploys to, each by the `name` it has in a [`system.json`](systems.md) (not an alias, no port). `[]`: it deploys to none (it sends a mail, it asks for an approval). Left out: not known, and every answer says so. **Never taken from the stage's name**: after a move `IST` may deploy to the old server and `IST Next` to the new one |
| `stages[].servers_from` | Required with a server: the variable or input that names it, as the program writes it, or who said it (a role, never a name) |
| `stages[].servers_check` | Written by the program when the definition names another server now: correct `servers` and `servers_from`, take it out |
| `uses[]` | Ids of `shared.jsonl`: `taskgroup:<name>`, `vargroup:<name>` |
| `variables[]`, `secrets[]` | Names only |

## `steps.jsonl`

One line per step of a stage whose steps are its `own`, and per step that another stage adds, turns on or runs with other files.

```json
{"stage": "DEV", "n": "6", "step": "Run load sql", "runs": ["deploy-framework/run.py"], "deploys": ["deploy-framework/sql/load/load_orders.sql"], "does": "loads the orders in batches", "changes": ["table:Shop.dbo.orders"], "rerun": "no", "why": "batches are committed one by one", "level": "verified"}
```

| Field | Rule |
| --- | --- |
| `stage`, `n`, `step` | Required. `n` is the number in the definition, steps that are off counted. `job` too, when the stage has several |
| `off` | `true` for a step that is turned off. Nothing has to be written about it; what was written before stays |
| `does` | Required. One sentence |
| `runs` | The scripts it starts |
| `deploys` | What it brings to the environment. A file it only reads or checks with goes into `runs`. Left out: it brings nothing. `"unknown"`: it brings something, and which files is not known. The program writes that for a step that names no file: say which, or take the field out |
| `picks` | Only when not every file of `deploys` goes: `changed`, `listed`, or `unknown` |
| `changes` | What is different afterwards, as ids or a few words |
| `rerun`, `why` | Required. May it run twice? `yes` or `no` with the reason the script or the definition gives; else `unknown`. A rerun that once went well is no reason |
| `level`, `evidence` | Required: a level of [the standard](README.md). `verified` only when the script was read; with `inferred`, `evidence` says from what |
| `more` | `pipeline.md#<heading>` (`pipeline.md#traps`) when one sentence is not enough |
| `group`, `when`, `goes_on_after_an_error` | From the definition |
| `check` | Written by the program when the step changed in the definition: read it again, correct the line, take `check` out |

## Writing it

In a task of kind `kb`, like the domains; the skill `ado-release-learn` of the tool pack `ado` goes through it. For an Azure DevOps release, `ado release-skeleton <definition> --out <task>/DEV/<knowledge base>/cicd` writes everything the definition says; run again after a change it keeps what was written, also when a step, a job or a stage got another name, and marks the steps that changed. What was written about a step that is gone it prints, so that it can be used elsewhere. What is left is reading: what each step does, which folders the build packs, what explains. `harness kb check --path <that folder>` names what is open.

Whether a definition changed since it was learned: `ado release-steps <definition> --since <cicd folder>/_snapshots/<pipeline>.json`. `harness kb stale` does not say it: the `harness` commands reach no CI system.
