# The knowledge base: built from the code, kept true

For a team that wants its agent to know its code base: how the harness helps you build a knowledge base from the code, how you can tell it is right, and what you can change for your own code. How to plug a finished knowledge base in is in [Configuration](03-configure.md#knowledge-base); every command is in the [Reference](04-reference.md).

**The quickest way**: click **Build a knowledge base** on the board's Knowledge base tab. The agent checks where you stand (`harness kb status`), explains each step in plain words, asks only for what you know, and leads you through the skills below. You can stop at any step and come back with "continue the knowledge base". This page is for when you want to know what happens underneath, or change it.

**See where it stands**: the book button at the bottom right of the board opens the knowledge base window. It shows the steps and the next one, each domain with its cards, learning progress, stale cards and last read, and the buttons that start the next chat. The number on the book button is the count of stale cards.

**Two numbers, one meaning everywhere**: a **domain** is a folder with a valid name under `domains/` of the knowledge base; a **card** is a line of a domain's `objects/index.jsonl` with an id. The Overview tiles, the Map, Settings, the setup guide and `kb status` (`totals`, and `count` of the domains step) give the same two numbers. A domain only listed in the README, or still learned in a task, has a row on Overview and Domains, but is not counted until it is written back; its row shows the cards it has in the task.

## The idea

- **The code is the source of truth.** The knowledge base is an index and a summary of it, read first because it is cheaper. Where the two disagree, the code wins.
- **It is a base, not a finished book.** About 95% of it can come from the code. The rest (traps, rules only people know, code that is in no repository) is added over time, by tasks and by what people answer. So it does not try to be complete on day one. It tries to be **honest**: every card says which commit it was read at, and every gap is written down where the next reader sees it.
- **Scripts do the structure; the model does the meaning.** Which objects exist, who uses what, in what order to learn them, whether a card's relations are right: a script, the same every time, no tokens. What an object is for, its rules, its traps: the model, reading the code.
- **Every step is checked before it lands.** Each step is a task with a plan you approve and a write-back you approve. Scripts check what can be checked: the form, the relations, the cited lines, the flows.
- **The harness never connects to an environment.** What only an environment can tell, a person runs and gives; the agent asks for it in a fixed place.

## What a domain looks like

A reader goes down only as far as the task needs:

```text
knowledge-base/
  README.md                         1. the domains, the glossary
  domains/<domain>/
    architecture.md                 2. purpose, flows, key data, where to start, traps, limits
    domain.yaml                        entry points, boundaries, open questions, the commits it was learned at
    objects/index.jsonl                one line per object: its source and the git sha it was read at
    objects/<type>.md               3. the cards, one file per type (sp.md, jobs.md, tables.md ...)
    discovery/                         inputs, not facts: research notes, the learn plan
  cicd/                                how the code gets to each environment, one folder per pipeline; read it with `harness kb cicd`
  systems/<code>/                      where it runs, one folder per business system; read it with `harness kb system`
  toolkit/                             how the map reads your code (below)
<the code>                          4. the source of truth
```

The form is fixed and checked by `harness kb check`: the [standard](../.harness/contracts/kb/README.md).

## Reading a domain, and where it runs

`harness kb domain` lists the domains; `harness kb domain <domain>` is one sheet of a domain: the page to read first, where its work starts, the code it was learned from, the pipelines that deploy it with the server of each stage, and its systems with the server and the connections of each environment. Each line ends in the next command where there is one, so the agent goes deeper only when the work needs it. The sheet comes with the answer when a task's domains are set.

`harness kb system` lists the systems; `harness kb system <code>` gives, for each environment (`--env` for one), the server, its operating system, its services and the connections into them, and who may get in; `harness kb system <server name or alias>` says which system a server belongs to. `systems/` holds only the structure, not the state of an environment. The skill `generic-kb-system-learn` writes it, in a `kb` task, and changes a part of a learned one ("add the server aliases of ORDS"). A name under `systems:` of a `domain.yaml` is the code of a system registered there: `harness kb check` reports a name nobody registered as an error. The form: [systems.md](../.harness/contracts/kb/systems.md).

### How the parts are tied together

| From | To | Where it stands |
| --- | --- | --- |
| A domain | Its systems | `systems:` of `domain.yaml` |
| A domain | The pipelines that deploy it | Worked out: the files a step deploys, against the objects of the domain |
| A stage of a pipeline | The servers it deploys to | `servers` of the stage in `pipeline.json` |
| A server | Its environment, its system, its connections | `system.json` |
| A system | Its repositories | Worked out from the domains |

An environment has no page of its own: it is a field of a server. A stage's name is not taken for an environment: a stage without `servers` is answered with "server not known".

Each of the three is learned on its own, in any order. The least to add later comes from this one: the systems, then the pipelines (they find the registered servers), then the domains (they name the systems). A domain learned first keeps a system nobody registered as an open question, and learning the system answers it. A domain's folder holds no server and no pipeline.

## The road, step by step

```mermaid
flowchart LR
    T[Toolkit<br/>once] --> M[Map<br/>each time] --> A[Audit] --> D[Domains<br/>once]
    D --> P[Learn plan] --> B[Batches<br/>one task each] --> S[Architecture]
    S --> K[Keep it true<br/>refresh, capture, questions]
```

| Step | Say in Copilot | The script | The model | You approve | Result |
| --- | --- | --- | --- | --- | --- |
| 1. Toolkit (once per code base) | "make a map of our repositories" | `kb survey`; `kb map --toolkit` tried until your known uses are all found | designs and writes the extractors for your stack | the design, then the write-back | `toolkit/` in the knowledge base |
| 2. Map (before each use) | none: the agent runs it | `kb map`: every object and every use; only changed files read again | none | none | a cache in `.harness/runtime/kbmap/` |
| 3. Audit | "can I trust the map?" | `kb audit`: a sample, then the score | reads the sample blind | the write-back | `toolkit/audit.md`: recall and precision per type |
| 4. Domains (once) | "which domains does our code have?" | `kb split` | names the groups, merges what is one piece of work | `DOMAINS.md` | the domains in `README.md` |
| 5. Learn plan | "learn the domain X from zero; the entry points are ..." | `kb order`: what the entry points reach, bottom up, in batches | opens one task for the domain; checks the entry points, reads a research note as leads | the plan, once (it lists every batch) | a task `learn-X` with one `TODO.md` step per batch |
| 6. Batches | "continue learn-X" (a new chat every two or three batches) | `kb index`, `kb cardcheck` | reads each object's code, writes its card, ticks the batch | nothing | cards, in the task |
| 7. Architecture and write-back | "continue learn-X" | `kb flows`, `kb cardcheck` | puts the paths into words | the write-back of the whole domain, once | the domain in the knowledge base |
| 8. Keep it true | none: the agent offers it (and, while the knowledge base is not built, the next step once per session at a stop of a task) | `kb stale`, `kb gaps` | fixes the cards a change touched; drafts what a task taught | each write-back | cards in line with the code |

The skills behind the steps: `generic-kb-toolkit-design`, `generic-kb-toolkit-build`, `generic-kb-toolkit-audit`, `generic-kb-domains`, `generic-kb-learn-plan`, `generic-kb-learn-batch`, `generic-kb-learn-synthesize`, `generic-kb-refresh`, `generic-capture-knowledge`. You do not need their names; say what you want, and the agent offers the right one. The one with a `/` runs only when you type it.

**Already have a knowledge base?** `generic-kb-migrate` moves a domain into the standard form (`kb migrate`). The shas are set at the commit the old index was written at, so `kb stale` then lists honestly what changed since. From there, step 8.

### What each step decides, and who

- **The toolkit decides what the map can see.** It is code your team owns, in the knowledge base. The harness ships none, only two samples: `.harness/examples/kb-toolkits/sqlserver/` (procedures, SQL Agent jobs, SSIS packages) and `spring/` (a Spring Boot service).
- **You decide the entry points and the boundaries.** `kb split` and a research note propose; the agent asks.
- **The script decides the order.** What an object uses is learned before it, so its card can point at the cards below it instead of reading their code again.
- **One task per domain, one batch at a time**: a batch is objects of one type, at most 20 and about 1500 lines of code in all (`--batch`, `--lines` of `kb order`). An object longer than that is a batch of its own and is read in parts. The cards stay in the task until the whole domain is written back, so the knowledge base never holds half a domain.
- **The model decides the words, under checks.** A card's relations line must equal the map's uses (`kb cardcheck`). Each rule cites the lines it is in (`L120-L145`), and the check makes sure they fall inside that object's code.

## See how the domains hang together

Open the knowledge base window (the book at the bottom right of the board, or the same button on the Enter screen) and press **Map**. The **Company** tab beside it lists what the company part of the knowledge base gives the agent (tools, standards), and the **Skills** tab lists the skills. It shows which domain uses which. What others build on stands left, and what comes last stands right. An arrow means "uses".

- **Who uses what**: each domain shows its cards, as on Overview. Click a domain to see what it uses and what uses it. Click a row to see the objects behind it.
- **If this changes**: click a domain to see which domains a change can reach, step by step.
- **Find a domain or an object**: an object tells you which domain it is in.

A domain that many use and that uses no other (a calendar, a log) stands in a row below the picture, with no lines, until you ask for them. Dashed lines show two domains that use each other. Objects a domain uses and no domain owns are listed too: a boundary, or a gap in what was learned.

The picture comes from the map (`kb map`) and the index of each domain, so it can miss what the map cannot see, such as dynamic SQL. It warns you when the map has not passed its audit.

## How you know the map is right

No map of code is complete, and the harness cannot promise yours is. It can measure it, and say where it is blind.

| Check | When | What it shows | What it cannot show |
| --- | --- | --- | --- |
| Known uses (`toolkit/facts.jsonl`) | every `kb map` | the 5 to 10 uses a person knew are all found | anything beyond those few; uses the map makes up |
| Files (`failed_files`, `empty_files`, `skipped`) | every `kb map` | a file the toolkit could not read, or found nothing in | a use missed inside a file it did read |
| Names (`missing`, `outside`, `unresolved`) | every `kb map`, `kb gaps` | names used but defined nowhere; other systems; names that fit nothing | whether a missing name is deleted code or a misread one: look at a few |
| **Audit** (`kb audit`) | after the toolkit changes, before learning | per type: recall (of the uses in the code, how many the map has) and precision (of the uses in the map, how many are real), with every difference and its line | types or forms not in the sample: take more with `--per-type`, another `--seed` |
| Learning | every batch | a use the code shows and the map lacks is noted and goes back to the toolkit | only what has been learned |

The audit reads a sample **blind**: the agent writes down every use it finds in the code before it looks at the map. Every difference is then looked up again at its line. A misreading is corrected, and only what is left counts against the map. The bar is 0.95 for both, per type. Below it, the differences are the examples the toolkit is fixed with.

**What no map sees**: SQL built at run time (`EXEC(@sql)`), a package chosen by a variable, a script or a command line a job step runs, configuration rows kept only in production, synonyms and linked servers it was not taught. These are marked `dynamic` or `outside`, and become open questions, not guesses.

### When the map finds too little: work started by name

Many data platforms do not call their work directly. A master job calls a wrapper with a job name in a string. A loop reads a configuration table and runs the package each row names. A folder of "retired" scripts holds jobs that still run. The map then shows the master job and the wrapper, and almost nothing below them. `kb order` gives a short list, and the cards cannot name the real chain, because `kb cardcheck` accepts only uses the map has.

An example, with made-up names. A learn task starts from `job:Nightly_Load`. `kb order` finds 6 objects; the team knows of about 40. The code of the first step shows why:

```sql
EXEC dbo.usp_run_job_by_name @job_name = N'Load_Sales';     -- a job started by its name
EXEC dbo.usp_run_tasks;                                      -- runs each package named in dbo.etl_task_config
```

and the rows of `dbo.etl_task_config` are written by `init/etl_task_config.sql` in the same repository. Three jobs that still run sit in a file ending in `.ignore` that no extractor is given.

Sort each hidden use by what the map can be taught:

| What you see | What to do |
| --- | --- |
| A wrapper given a literal name | Teach the toolkit the wrapper (`by_name` in the sample toolkit). The map then has the use for every caller |
| A loop over configuration rows that a script in a repository writes | Teach the toolkit the script, or declare each use in `toolkit/declared.jsonl` with the script line as evidence |
| Files no extractor is given | Add a glob. Until then the objects are not in the map, and `kb index` refuses them |
| A name built at run time, or rows only in production | It stays `dynamic`: an open question, not a guess |

What the agent does when it meets this:

1. **In the learn plan**, when `kb order` finds far fewer objects than you expect, it reads the first steps, names the pattern, and offers two roads: fix the map first (a toolkit task, then plan again), or learn now and collect the hidden uses.
2. **While learning**, each hidden use goes into `discovery/hidden-uses.jsonl` of the domain, in the form of `declared.jsonl`: from, kind, to, how, and the evidence line. Cards still name only what the map has.
3. **In the toolkit task**, those lines are the input: what a rule can read is taught to the extractor, the rest goes into `declared.jsonl`. `kb map` checks every evidence line on each run. A line whose code changed is `stale` and left out until someone reads it again.
4. **After the write-back**, `kb cardcheck` on the other learned domains shows which cards now leave out a use. A declared use left out is a warning, not an error, so other domains keep working while they catch up.

The rules are in [map.md](../.harness/contracts/kb/map.md#calls-by-name-configuration-rows-and-dynamic-sql).

## What the code cannot tell

`open_questions` in the `domain.yaml` of each domain holds what only people can settle: code that is in no repository (`kb gaps` says where git had it last), a value known only at run time, sources that disagree, a decision. An entry names the object, says what is not known and why it matters, and gives a read-only command or query a person can run as it is. The agent asks at its next stop, never in the middle of work.

- **Answered**: the answer goes into the card and the entry is taken out.
- **Refused**: the entry stays with `declined: <why>`, and is not asked again.
- `harness kb show <object>` gives the open questions of an object with its card; `harness kb status` and the Knowledge page count them.

**What does not go in**: what happened on one day (a run, a failure, one RCA after another), and the state of an environment (is a job enabled, its schedule there). What an RCA found that stays true goes to a card or to the traps of `architecture.md`.

A domain written before may still hold `environment.md`, `requests.md`, `exam.md` or `tasks/`. Nothing reads them any more, and nothing deletes them. `harness kb check` warns while a `requests.md` has rows without an answer: move those to `open_questions`.

## Versions: as of when

- Every index line holds the git sha of the source file when its card was written. `kb stale` compares it with the base branch now and lists the cards whose code changed; `--diff` shows only the change. `generic-kb-refresh` fixes the lines it touches and stamps the card again.
- Every card says `Level: verified (read in <repo> at <commit>)`.
- `domain.yaml` holds the commit of each repository the domain was learned at.
- A source that was deleted keeps its card only with `source_missing` and level `unknown`, so it does not read like checked knowledge.

## What goes into `company/`

`company/` in the knowledge base is what is the company's, not one domain's. `harness company sync` makes the copies Copilot needs.

| Goes in | Where |
| --- | --- |
| The skill prefix (the first word of the company's own skills; your `user.override.json` wins, `doctor` says when they differ) | `company.json`: `{"skill_prefix": "acme"}` |
| Which factory tool packs are on | `tools/packs.json`: `{"use": ["ado", "sqlserver"]}` |
| Tool packs the company wrote (not named like a factory pack) | `tools/packs/<name>/` |
| Connections, without secrets | `tools/connections.json` |
| The recipe for each colleague's computer (CA bundle host and proxy, where a program is installed, as `{label, hint, program}`; no secret) | `tools/computer.json` |
| SOP skills (no tool: `<prefix>-<name>`) | `skills/` |
| Instructions for the agent, any number: `<name>.instructions.md` (a file with another name is not read by Copilot and is marked `not used`) | `instructions/` |
| Standards, one file per area: code, a language, where files go, testing, deployment ([03 Configure](03-configure.md#code-standards)) | `standards/*.md` |

Each instructions file is copied to `.github/instructions/` as `<prefix>-<name>.instructions.md`; `knowledgebase.instructions.md` (how to read the knowledge base) keeps its name and replaces the one the harness ships. A file you take out of `instructions/` is taken back by the next sync you ask for (it goes to `.harness/runtime/company-backup/`). Skills are not copied: they are read where they lie ([10 Skills](10-skills.md#6-your-own-skills)). The SOP skills of a tool pack come with the pack, as `<pack>-<name>`. Never put in `company/`: `.env`, accounts, passwords, tokens, certificates or a CA bundle. They stay on each computer.

## Make it yours

| What | Where | Notes |
| --- | --- | --- |
| What a code object is, what a use is, which types are entry points, which folders are retired, words to ignore in names | `toolkit/toolkit.json` and the extractors, in the knowledge base | The main thing a team changes. Through `generic-kb-toolkit-build` and a write-back; then audit again |
| The uses everyone knows | `toolkit/facts.jsonl` | Add one whenever a map misses something a person knew |
| How many entry points make an object shared | `shared_min` in `toolkit.json`, or `--shared-min` | Lower it when one domain swallows everything |
| Batch size | `--batch`, `--lines` of `kb order` | Defaults 20 objects, 1500 lines |
| The bar of the audit | `--min` of `kb audit` | Default 0.95 |
| Boundaries of a domain | `--stop` of `kb order`, `boundaries` in `domain.yaml` | Framework code, another team's code |
| How your team writes cards, words, traps it knows | a `domain-<domain>-...` skill in the knowledge base, and the glossary | See [Configuration](03-configure.md#skills) |
| The production list (what runs that no repository has) | a read-only query in `toolkit/inventory/` | A person runs it; `kb gaps --inventory` compares |

Leave the `generic-*` skills and the standard as they are: an upgrade of the harness replaces them. Put what is yours into the knowledge base (the toolkit, domain skills, the glossary), where an upgrade never writes.

## An example: spring-petclinic

The `spring` sample toolkit was built on the open-source spring-petclinic by following steps 1 and 2. The outputs below are from that repository, cut short.

```text
kb map     58 objects from 35 files; facts 6 of 6 found; 0 failed, 0 empty
kb split   domains: owner-pet (OwnerController, PetController, VisitController), vet, welcome, crash
           shared: class:BaseEntity, class:NamedEntity, class:Person
kb order --entry OwnerController --entry PetController --entry VisitController
           batch 1 table       owners, pets, types, visits
           batch 2 entity      PetType, Visit, Pet, Owner
           batch 3 repository  PetTypeRepository, OwnerRepository
           batch 4 controller  OwnerController, PetController, VisitController
kb flows --entry VetController
           controller:VetController -uses-> entity:Vet -maps-> table:vets
           controller:VetController -uses-> repository:VetRepository -reads-> entity:Vet
```

The tables are learned before the entities that map them, and the controllers last, so a controller's card points at the cards below it.

## Questions

**The map misses uses I can see in the code.** Note three examples (file, line, the use). `generic-kb-toolkit-build` fixes the extractor with them, and `kb audit` measures again. Never add a use to a card by hand: `kb cardcheck` refuses it, and the next object of that form would be missed too.

**We have a research note (from a search over our runbooks).** Give it to `generic-kb-learn-plan`. It is kept as it came, in `discovery/`, and used for leads: entry points to check, claims to look for in the map. Only the code makes a card `verified`.

**Learning stopped halfway.** Say "continue learn-X" in a new chat: the task keeps its plan and its approval, and the next batch is the first one `kb order` gives once what is learned is left out. `harness kb status` names the task and how many batches are left.

**A long procedure (thousands of lines).** It is a batch of its own. The agent reads it in parts, cites lines for every rule, and its card may be longer (one line per 10 of code).

**The code changed after we learned it.** The agent sees it: `task fetch` marks stale cards, `kb stale` lists them, `generic-kb-refresh` fixes them from the diff.

**How much does it cost?** The map, the order, the checks: scripts, no tokens. The tokens go into reading code once per object, and into the cards. See [Cost](06-cost-optimization.md).
