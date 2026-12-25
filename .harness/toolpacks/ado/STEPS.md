# ado: the steps of a classic pipeline, and a YAML file checked (smars-beta, 0.6.3-smars.10)

On the line `smars-beta` only: kept apart from `README.md`, which `main` has too. Code in `lib/ado_steps.py` (not in `bin/`: every file there is a program on the agent's PATH); `bin/ado` loads it, and without the file has no step commands. Tests: `.harness/tests/test_ado_steps.py`. Skill: `ado-release-edit`.

```
ado step-add    (TARGET) (--after STEP | --before STEP | --first | --last) (--like STEP | --task NAME[@MAJOR]) [--name N] [--input K=V ...] [--disabled] [--check]
ado step-set    (TARGET) --step STEP [--input K=V ...] [--name N] [--enable | --disable] [--check]
ado step-move   (TARGET) --step STEP (--after STEP | --before STEP | --first | --last) [--check]
ado step-remove (TARGET) --step STEP [--check]
TARGET: --def D --stage S [--job J] | --release ID --stage S [--job J] | --build P [--job J] | --taskgroup G
```

| Option | What changes | Written with |
| --- | --- | --- |
| `--def` | a release definition: every release created after it | Definitions - Update (`PUT release/definitions`) |
| `--release` | one release: only a stage not deployed yet (`notStarted`, `scheduled`) | Releases - Update Release (`PUT release/releases/{id}`, the stage's `deployPhasesSnapshot`) |
| `--build` | a classic build pipeline: every run queued after it, on every branch. A YAML pipeline is refused, with the file its steps are in | Definitions - Update (`PUT build/definitions/{id}`) |
| `--taskgroup` | a task group: every pipeline that uses it; the output names the release definitions and classic builds that do | Taskgroups - Update (`PUT distributedtask/taskgroups/{id}`) |

- A step is its name (any case) or `#N`, the Nth step of the job. Two steps with one name: `#N`. A name that is a step inside a task group the job uses is refused with the `--taskgroup` to use.
- `--like` copies a step of the same job (or the one step of that name in another stage), with its task, version and inputs; `--input` changes the inputs it has, nothing else. `--task` takes the task definition by name (`GET _apis/distributedtask/tasks` of the organization), the newest of its major version, with its inputs' default values.
- The whole object is read, one step changes in memory, and the whole is written back. A definition, a build pipeline and a task group go back with the revision they were read with: a change made by someone else in between is refused by Azure DevOps. A release has no revision: the last write wins (as with `release-set`).
- `step-move` stays inside one job. `#N` counts the steps as they are before the move. `step-remove` prints the whole step it takes out (a value whose name says it is a secret is not shown). Both say when another step reads an output variable of the step (`$(refName.x)`) and would now run before it, or without it.
- Two build pipelines of one name in two folders: the id is asked for.
- Who uses a task group: the release definitions listed with `$expand=environments`, and the classic builds listed with `includeAllProperties` and `processType=1` (up to 1000 each). When the list comes without steps, or may be cut, the output says so and never says "none".
- The gate holds the four as writes. A line that ends in `--check` is a read: it says what would change and writes nothing. The gate reads the line without its quotes, so `ado` refuses any value that holds the word `--check`.
- The held card: the title says what changes where (`Add a step to IST of release definition orders-release`), the note how far it reaches, the facts each option (`def`, `release`, `build`, `taskgroup`, `stage`, `job`, `step`, `after`, `before`, `like`, `task`, `name`, `input`, `switch`).
- Not done: moving a step to another job or stage (copy it there, delete it here); deleting or moving a stage, a job or a pipeline; triggers, approvers. Checked against a stand-in server only; the first real run should be a `--check`, then a change on a definition made for trying.

## A classic build read, a YAML file checked (`lib/ado_build.py`)

```
ado pipeline <id|name> --steps [--inputs] [--job J]      the steps of a classic build, numbered per job as `step-set --build` counts them
ado pipeline <id|name> --step '#N' [--job J]             one step whole
ado yaml-check <id|name> --file F [--branch B] [--param K=V ...] [--out FILE]
ado yaml-check <id|name> --branch B                      what is on a pushed branch, its templates too, against the default branch
```

- The steps of a YAML pipeline are a file of the repository: the agent changes it like code (skill `ado-yaml-edit`). There is no command that writes it.
- `yaml-check` is Pipelines - Preview with `previewRun: true`, always: Azure DevOps checks the text, expands the templates and makes no run. It prints the faults, or what the change does to the expanded YAML against the branch on the server; `--out` writes the whole expanded YAML into the task folder. The gate runs it as a read.
- It sends the pipeline's own file and refuses any other. Templates are read from the branch on the server: a changed template is checked only once it is on a branch (`--branch B` without `--file`). The output names the templates this holds for.
- Not checked against a real server: the shape of a classic build's jobs and steps (Microsoft's page of Definitions - Update does not show it), and whether its secret variables keep their values when the definition is written back without them. The first real change should be on a copy made for trying.

## Reading a large definition: `ado release-steps`

`ado release-def --inputs` prints every step of every stage, each input cut at 160 characters. For a definition of many stages that is thousands of lines saying nearly the same several times, and an inline script is never whole. `ado release-steps` reads the same definition in parts. It only reads, and it never prints a variable's value.

```text
ado release-steps <definition>                              an overview: per stage how it starts, who approves, how many steps
ado release-steps <definition> --stage S [--all] [--inputs]  the steps of one stage, numbered per job (#N, as step-set counts them)
ado release-steps <definition> --stage S --step STEP [--job J]   one step whole: task, condition, every input not cut
        --out FILE    write the answer into FILE (in the task folder) and print one line
```

- **Overview.** A stage whose steps equal an earlier stage's says `the same as DEV`. One that differs a little says `as DEV, with 3 differences` and lists them: `~` a step that differs (turned on or off, another condition, which inputs), `+` a step only here, `-` a step only in the other. A stage unlike any earlier one says `its own`.
- **One stage.** The steps that are turned off are one line (`off: #3 Old copy`); `--all` lists them like the others. A task group shows the steps inside it as `#4.1`, `#4.2`. `--inputs` adds the inputs, cut at 160 characters, with how long the whole is.
- **One step.** `STEP` is its name or `#N`; `#N.K` is a step inside a task group. An inline script is printed line by line. With several jobs in the stage, `--job` (its name or number) says which.
- `--json` gives the same rows as JSON.

### For what is written about a definition: files, a snapshot, what changed

```text
ado release-steps <definition> --stage S --files          the files each step names in its inputs (a script, a SQL file, a package)
ado release-steps <definition> --snapshot --out FILE      the revision and one mark per step, as JSON
ado release-steps <definition> --since FILE               what changed since that snapshot
```

- `--files` is where to look in the repository for what a step runs. It reads the inputs only: a file that a script opens by itself is not there.
- A snapshot holds names, the revision and a mark (a hash) per step: no input and no variable's value. Keep it beside the notes or cards written from the definition.
- `--since` says `nothing changed` or lists, per stage, the steps put in (`+`), taken out (`-`), changed, turned on or off (`~`), a change of approvals or of how the stage starts, variables that came or went (names only), and a task group with a new revision. What is listed is what the notes must be read against again.

## What the last releases did: `ado release-history`

For a knowledge card about a pipeline: per step, what its failures look like and how long it takes, from what really ran. It reads the last N releases of a definition (the list, then each release) and only reads (GET).

```text
ado release-history <definition id|name> [--top N] [--stage S] [--out FILE] [--json]
```

With `--stage`, a step's `#N` is its number in the definition as it is now (a step turned off counts), so it can be given to `ado release-steps --step` and `ado step-set --step` as it is. A step that ran and is not in the definition any more has no number.

- **Without `--stage`:** the first line says how many releases were read and their dates. Then one line per stage: attempts read (a stage a release never deployed counts as `not deployed`), succeeded, failed, cancelled, the median time of a successful deployment (first task start to last task end, printed `4m10s`), and the steps that failed most (top 3, name x count). A deployment that succeeded in part counts as succeeded.
- **With `--stage`:** one line per step in the order and `#N` numbers (per job) of the stage's latest deployment: runs, failed, skipped, median time of the runs that succeeded. Under a step that failed: up to 3 distinct failure messages (the first issue of the task, one line, cut at 200 characters), each with its count and the latest release where it happened. `then: rerun succeeded N of M times` says how often a later attempt of the same stage in the same release got the step through. Steps that only older releases had (renamed, removed) come last under `only in older releases`.
- `--top` is 1 to 50 (default 20). `--out FILE` writes into the task folder, not into `.harness` or `.github`. `--json` gives the same facts as JSON. No variable value is ever printed.

## A new stage, its variables, a new definition: `ado stage-add`, `ado var-set`, `ado def-clone`

`stage-add` and `def-clone` make something new as a copy of what a release definition already has; `var-set` changes the variables. Code in `lib/ado_defedit.py`; the same write function as `step-add` (`put_definition` in `lib/ado_steps.py`). Tests: `.harness/tests/test_ado_defedit.py`. There is no delete.

```
ado stage-add --def D --like STAGE --name N [--after STAGE | --before STAGE | --first | --last] [--start after:STAGE | manual | release] [--var K=V ...] [--check]
ado var-set --def D [--stage S] [--var K=V ...] [--new K=V ...] [--check]
ado def-clone D --name N [--folder PATH] [--count N] [--check]
```

**`stage-add`** puts a new stage into a classic release definition as a copy of one of its stages.

- The copy has the new name and everything else of the stage it copies: steps, variables, approvals, options. The ids that Azure DevOps hands out (the stage's, its approvals', its deploy step's, its jobs') are left out, so the server gives new ones. Ids that point elsewhere (an approver, a task, a variable group) stay.
- Place: right after the stage copied, unless `--after`, `--before`, `--first` or `--last` says otherwise. All stages are numbered 1 to n again, in order. The other stages are not changed in any other way.
- Start: by default the new stage starts after the stage it is placed behind (when that one has succeeded). As the first stage it starts with the release. `--start manual` gives it no condition (it is deployed by hand). `--start release` starts it with the release. `--start after:STAGE` picks the stage it waits for.
- The stage that came after the place keeps its own start condition. If it should now wait for the new stage, change it in Azure DevOps.
- A name that a stage has already is refused.
- Stage variables are copied with the stage; `--var` gives the new stage its own value. The output names those that keep the value of the copied stage (a server that stays the same means the same place). A secret variable has no value in the copy (Azure DevOps does not return it): the output lists the names.
- The definition goes back with the revision it was read with: a change made by someone else in between is refused by Azure DevOps. Releases already created do not get the new stage.

**`var-set`** changes variables of the definition, or with `--stage` of one stage, and prints each old and new value.

- `--var` takes a name that is there; with `--stage` also one the definition has, and the stage then has its own value. A name that is nowhere is refused, with the names there are: `--new` adds it.
- A secret variable, or a value under a name that says it is a secret, is refused: the person sets it in Azure DevOps.
- A definition's value that a stage overrides does not change that stage: the output names those stages.
- Not here: the variables of a build pipeline, a variable group.

**`def-clone`** creates a new release definition as a copy of one (`POST release/definitions`).

- Left out of the copy: the ids, the revision, the dates and the people who created and changed it, the last release, and the ids inside the stages.
- A copy never starts by itself: its triggers are empty and so is every stage's schedule. The output says so. Turn them on in Azure DevOps when the copy should run.
- `--folder` sets the folder of the copy; without it the copy stays where the original is.
- `--count N` (2 to 10) makes N copies named `NAME-1` to `NAME-N`.
- A name that a release definition has already is refused before anything is written.
- Secret variables: Azure DevOps never returns a secret's value, so the copy has them with no value. The output lists their names (of the definition and of each stage) under "secret variables to fill in by hand". Do that in the Variables of the new definition before it runs.

All three: `--check`, written last, reads and says what would be written, and writes nothing. The gate holds both as writes, and lets a line that ends in `--check` run as a read. Checked against a stand-in server only; the first real run should be a `--check`, then a copy that is made for trying.

## A definition into the knowledge base: `ado release-skeleton`

```text
ado release-skeleton <definition> --out .workspace/sandbox/tasks/<task>/DEV/<knowledge base>/cicd
```

Writes the files of the knowledge base's `cicd/` folder ([their form](../../contracts/kb/cicd.md)) that the definition can fill: `pipeline.json` (artifacts, stages, how the stages differ, names of variables), `steps.jsonl` (a line per step, with the files it names), `_snapshots/<pipeline>.json`, and the pipeline's lines in `index.jsonl` and `shared.jsonl`. For each stage it also writes the server it deploys to (`servers`), when the stage's own variables, its variable groups or the inputs of its steps name exactly one server that a system of the knowledge base registers; several, or none, are listed for the reader to settle. It writes no other variable value, no input and no script, and only into a task's `DEV/`, once the plan of the task is approved. The skill `ado-release-learn` goes through the whole learning.

What a step does, what it changes and whether it may run twice is left to write; `harness kb check --path <the folder>` names what is open. Run again after the definition changed: a step that is the same keeps its line, a step that changed or got another name keeps its text and gets `check`, an error of `kb check` until somebody read it again. What was written about a step that is gone is printed, not lost. The folder stays the same when the definition is renamed.

## Why a release failed: `ado release-why`, `ado release-diff`

```
ado release-why <release> [--env E] [--out DIR]
ado release-diff <release> --env E [--with RELEASE]
```

A log is cut without a list of error words or error formats: logs come from every language and tool, and such a list is never whole. Lines that differ only in numbers, times or ids are shown once and counted; a kind of line that the log of the same step in the last good release has too is background, unless its numbers say something else (marked `~`: `rows loaded: 0`, another status code, a line that comes far more often, or a number that stands out among the many lines like it); the marks `##[error]` of Azure DevOps say where it gave up. What is left out is named with its line numbers, and lines left out only because of the limit (120 lines, 16,000 characters) are counted apart. `ado why` does the same for a pipeline run, against the last good run of the branch.

`release-diff` says what differs; it never says what the cause is. It prints the names of variables whose value differs, not the values. A step's inputs are printed; a value that an input's name, or a `password=` inside it, calls a secret is not, but a secret typed into a script in another way cannot be told: keep secrets in secret variables. It cannot see a change inside a variable group or a task group, and says so. `--out` of `why`, `log`, `release-why`, `release-log` and `attachments` writes only below the folder the program runs in, not into a folder of the harness; outside `.workspace` only a new .txt, .log, .md, .json or .csv file.
