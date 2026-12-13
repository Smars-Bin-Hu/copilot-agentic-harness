---
name: ado-release-edit
description: 'Change the steps of an Azure DevOps classic release pipeline with the ado program: add a step after or before another (a copy of a step there, or a task by name), change a step''s inputs or name, turn a step on or off; in a release definition, in one release not deployed yet, or in a task group. Also add a stage that is a copy of another, and copy a whole definition. Use when the user asks to edit a release pipeline, add a script step to a stage, change the arguments or the script a step runs, or turn a step off. Keywords: edit release pipeline, add step, add stage, copy pipeline, clone definition, add task, release step, task group, step inputs, arguments, disable step, release definition.'
type: unit
specificTo: generic
---

# Changing the steps of a classic release with `ado`

Find the connection first: `harness connections find <words>` (system and environment). If two fit, ask the user which; never guess. With more than one connection, give it as `ado --conn <name> step-add ...`.

**Do not use `az rest`, `az pipelines` or `az devops`, and do not write the definition's JSON yourself**: `ado step-add` and `ado step-set` read the whole definition, change one step, and write it back with the revision they read, so nothing else changes.

## When to Use This Skill

- "Add a step after *Run load sql* in IST that runs *load_customers.sql*".
- "Change the arguments of the step *Run load sql*", "turn off the step *Old cleanup*".
- Only YAML pipelines are not this: their steps are in the repository; change the file and open a pull request.

## What is changed

Name exactly one, as the user asked:

| Option | What changes | Who is touched |
| --- | --- | --- |
| `--def <definition>` | the release definition | every release created after it; releases already created keep their steps |
| `--release <id>` | one release | only that release, and only a stage that has not been deployed |
| `--taskgroup <name>` | a task group | every pipeline that uses it |

When the user says "the pipeline", it is `--def`. Use `--release` only when they name one release; use `--taskgroup` only when the step is inside a task group (`ado` says so when you name such a step with `--def`).

## Step-by-Step Workflows

0. `harness kb cicd <definition>`: when the pipeline was learned, its page says what to change for which wish, and its traps.
1. Look first: `ado release-steps <definition> --stage <stage>` for a large definition (one step whole: `--step '#N'`), or `ado release-def <definition> --inputs` (the definition by id or name; `ado release-defs --name <part>` when unsure). It shows every stage, its jobs and steps in order (task groups unfolded) and each step's inputs. Find the step to change, or the step to put the new one after, and a step that already does what the new one should do (the same task: a Python script of the framework repository, a PowerShell, a SQL run).
2. Write the command, with `--check` as its last word, and run it. It reads, says what would change and lists the job's steps as they would be, and writes nothing. For a task group it also lists the release definitions that use it.
   - A new step like one that is there (the usual way: the same task, version and inputs, then the inputs that differ):
     `ado step-add --def <definition> --stage <stage> --after "<step>" --like "<step to copy>" --name "<new name>" --input "arguments=<new arguments>" --check`
   - A new step of a task by its name (only when no step there is like it): `--task PowerShell@2` (or `PythonScript`, the newest major without `@`), each input with `--input name=value`.
   - Exactly one target (`--def`, `--release`, `--taskgroup`), exactly one place (`--after "<step>"`, `--before "<step>"`, `--first`, `--last`) and, for `step-add`, exactly one source (`--like` or `--task`).
   - A stage, a job or a step is its name in any case, or for a step `#N`, the Nth step of the job (as the listing numbers them). Two steps with one name: `#N`.
   - Input names: those the step to copy has in the `release-def --inputs` listing (`arguments` in the example is only an example). Quote each value as one word: `--input "arguments=--sql sql/load_customers.sql"`.
   - Several steps could be the one to copy (two Python steps that run different things): ask the user which, naming them.
   - A stage with more than one job: add `--job "<job>"`.
   - Change one step: `ado step-set --def <definition> --stage <stage> --step "<step>" [--input name=value ...] [--name "<new name>"] [--enable | --disable] --check`.
   - A new stage like one that is there: `ado stage-add --def <definition> --like <stage> --name <new stage> [--after <stage> | --before <stage> | --first | --last] [--start after:<stage> | manual | release] --check`. Without `--start` ask the user how it starts; `manual` starts nothing by itself.
   - A copy of a whole definition, to try a change away from the real one or to make several alike: `ado def-clone <definition> --name <new name> [--folder <path>] [--count N] --check`. The copy has no trigger and no schedule, and it deploys to the same places as the original: say so, and change what must differ before a release of the copy is created. Secret variables come over with no value: the user fills them in by hand.
3. Tell the user what the check said: where the step goes, what it runs, and who is touched (the "Who is touched" column; for a task group, the definitions it listed).
4. Run the same command without `--check`. It is held for the person's approval: tell the user what waits, wait for the answer, and run the same command again once it is approved.
5. Show the result: `ado release-def <definition> --inputs` for the stage you changed.

## Gotchas

- `--check` goes last, alone. A value that holds the word `--check` is refused.
- There is no delete. To take a step out, `--disable` it.
- An input that the step does not have is refused, with the inputs it has. Copy the input names from `release-def --inputs`, never guess them.
- A new step needs a name no other step of the job has: `--name`, needed with `--like`; with `--task` the task's own name is taken when you give none.
- A step named with `--def` that is inside a task group is refused, and the message names the task group: run the command again with `--taskgroup "<that name>"`, after telling the user that every pipeline using it changes.
- A stage of a release that is deploying, or that was deployed, cannot change: change the definition and create a new release (`ado release-create`, skill `ado-release`).
- A secret is never put into an input on the command line; it stays a variable (`$(Name)`) the step reads.
- Azure DevOps refuses the write when someone changed the definition or the task group after `ado` read it: read it again and run the command again. A release has no such check: change one release only when no one else is changing it.
- For a task group, `--check` names who uses it. When it says it could not tell, or that it read only part of the list, say so to the user: do not present it as "no one".
