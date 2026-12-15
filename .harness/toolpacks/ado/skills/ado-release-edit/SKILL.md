---
name: ado-release-edit
description: 'Change a classic Azure DevOps pipeline (release or build) with the ado program: add, change, move, switch off or delete a step, in a release definition, one release not deployed yet, a classic build or a task group; add a stage as a copy of another with its own variable values, change variables, copy a release definition. Use when the user asks to edit a release or classic build pipeline, its stages, steps or parameters. Keywords: edit release pipeline, classic build, add step, add task, delete step, move step, disable step, add stage, stage variables, copy pipeline, task group.'
type: unit
specificTo: generic
---

# Changing the steps of a classic release or build with `ado`

Find the connection first: `harness connections find <words>` (system and environment). If two fit, ask the user which; never guess. With more than one connection, give it as `ado --conn <name> step-add ...`.

**Do not use `az rest`, `az pipelines` or `az devops`, and do not write the definition's JSON yourself**: `ado step-add`, `step-set`, `step-move` and `step-remove` read the whole definition, change one step, and write it back with the revision they read, so nothing else changes.

## The task: kind `other`

This work changes Azure DevOps itself, not a file of a repository. It is a task of kind `other`: the plan, the `DEV/` folder and the promote of a `dev` task have nothing to carry here.

- Before the first write (the `--check` runs may come first), write `REQ.md`: what changes, where, and "Done when". The person confirms it on the board. Then the writes, each held for its own approval.
- In a task of another kind, say once to the user that `other` fits this work, then go on.

## When to Use This Skill

- "Add a step after *Run load sql* in IST that runs *load_customers.sql*".
- "Change the arguments of the step *Run load sql*", "turn off the step *Old cleanup*", "move the check before the load", "delete the step *Old copy*".
- The same for a classic build pipeline ("add a step to the build of orders").
- Not a YAML pipeline: its steps are a file in the repository, skill `ado-yaml-edit`. `ado pipeline <name>` tells them apart: after `yaml` a YAML pipeline has a file, a classic one has `-`.

## What is changed

Name exactly one, as the user asked:

| Option | What changes | Who is touched |
| --- | --- | --- |
| `--def <definition>` | the release definition | every release created after it; releases already created keep their steps |
| `--release <id>` | one release | only that release, and only a stage that has not been deployed |
| `--build <pipeline>` | a classic build pipeline (no `--stage`) | every run queued after it, on every branch |
| `--taskgroup <name>` | a task group | every pipeline that uses it |

When the user says "the release" or "the deployment pipeline", it is `--def`; "the build" is `--build`. When "the pipeline" could be either, look with `ado release-defs --name <part>` and `ado pipelines --name <part>`, and ask when both have one. Use `--release` only when they name one release; use `--taskgroup` only when the step is inside a task group (`ado` says so when you name such a step with `--def`).

## Step-by-Step Workflows

0. `harness kb cicd <definition>`: when the pipeline was learned, its page says what to change for which wish, and its traps.
1. Look first: `ado release-steps <definition> --stage <stage>` for a large definition (one step whole: `--step '#N'`), or `ado release-def <definition> --inputs` (the definition by id or name; `ado release-defs [--name <part>]` when unsure; IST or PROD is a stage, not the name of a definition: ask which pipeline). It shows every stage, its jobs and steps in order (task groups unfolded) and each step's inputs. For a build: `ado pipeline <name> --steps` (`--inputs`; one step whole: `--step '#N'`). Find the step to change, or the step to put the new one after, and a step that already does what the new one should do (the same task: a Python script of the framework repository, a PowerShell, a SQL run).
2. Write the command, with `--check` as its last word, and run it. It reads, says what would change and lists the job's steps as they would be, and writes nothing. For a task group it also lists the release definitions that use it.
   - A new step like one that is there (the usual way: the same task, version and inputs, then the inputs that differ):
     `ado step-add --def <definition> --stage <stage> --after "<step>" --like "<step to copy>" --name "<new name>" --input "arguments=<new arguments>" --check`
   - A new step of a task by its name (only when no step there is like it): `--task PowerShell@2` (or `PythonScript`, the newest major without `@`), each input with `--input name=value`.
   - A classic build has no stage: in every command here, `--build <pipeline> [--job "<job>"]` stands where `--def <definition> --stage <stage>` is, for example `ado step-remove --build <pipeline> --step "<step>" --check`.
   - Exactly one target (`--def`, `--release`, `--build`, `--taskgroup`), exactly one place (`--after "<step>"`, `--before "<step>"`, `--first`, `--last`) and, for `step-add`, exactly one source (`--like` or `--task`).
   - A stage, a job or a step is its name in any case, or for a step `#N`, the Nth step of the job (as the listing numbers them). Two steps with one name: `#N`. Else write the name: the person reads it on the approval card.
   - Input names: those the step to copy has in the `release-def --inputs` listing (`arguments` in the example is only an example). Quote each value as one word: `--input "arguments=--sql sql/load_customers.sql"`.
   - The user's words ("the load", "the mail step") are not always a step's name. When more than one step of the listing could be meant, ask, naming them.
   - Several steps could be the one to copy (two Python steps that run different things): ask the user which, naming them.
   - A stage with more than one job: add `--job "<job>"`.
   - Change one step: `ado step-set --def <definition> --stage <stage> --step "<step>" [--input name=value ...] [--name "<new name>"] [--enable | --disable] --check`.
   - Move one step inside its job: `ado step-move --def <definition> --stage <stage> --step "<step>" (--after "<step>" | --before "<step>" | --first | --last) --check`. Into another job or stage: `step-add --like` there, then `step-remove` here, each with its own approval.
   - Delete one step: `ado step-remove --def <definition> --stage <stage> --step "<step>" --check`. **Only when the user said delete or remove.** "Not for now", "skip it", "stop it" is `step-set --disable`, which is undone with one command. "Take it out", "get rid of it": ask which of the two.
   - `#N` is counted anew after each add, move or delete: list the steps again before the next command, or use names.
   - A new stage like one that is there: `ado stage-add --def <definition> --like <stage> --name <new stage> [--after <stage> | --before <stage> | --first | --last] [--start after:<stage> | manual | release] [--var <name>=<value> ...] --check`. Without `--start` ask the user how it starts; `manual` starts nothing by itself. The check names the variables that keep the copied stage's value: a server or a database among them means the new stage deploys to the same place. Ask for its own value when the user gave none.
   - Variables: `ado var-set --def <definition> [--stage <stage>] --var <name>=<value> [--new <name>=<value>] --check`. `--var` is for a variable that is there, `--new` for one that is not. A secret is set by a person in Azure DevOps. One release only: `ado release-set`.
   - A copy of a whole definition, to try a change away from the real one or to make several alike: `ado def-clone <definition> --name <new name> [--folder <path>] [--count N] --check`. The copy has no trigger and no schedule, and it deploys to the same places as the original: say so, and change what must differ before a release of the copy is created. Secret variables come over with no value: the user fills them in by hand.
3. Tell the user what the check said: where the step goes, what it runs, and who is touched (the "Who is touched" column; for a task group, the definitions it listed). For a delete, also what the step did, from the printed step, and every line that starts with `look:`; keep the printed step so that it can be put back: in the task's LOG.md, or with no task in your answer to the user.
4. Run the same command without `--check`. It is held for the person's approval and has written nothing: tell the user what waits, wait for the answer, and once it is approved run the line the wait gives you, `harness run <handle>`, alone. That run writes.
5. Show the result: `ado release-steps <definition> --stage <stage>`, or `ado pipeline <name> --steps` for a build.

## Gotchas

- `--check` goes last, alone. A value that holds the word `--check` is refused.
- There is no delete of a stage, a job or a pipeline: a person does that in Azure DevOps.
- An input that the step does not have is refused, with the inputs it has. Copy the input names from `release-def --inputs` or `pipeline --steps --inputs`, never guess them.
- A new step needs a name no other step of the job has: `--name`, needed with `--like`; with `--task` the task's own name is taken when you give none.
- A step named with `--def` that is inside a task group is refused, and the message names the task group: run the command again with `--taskgroup "<that name>"`, after telling the user that every pipeline using it changes.
- A stage of a release that is deploying, or that was deployed, cannot change: change the definition and create a new release (`ado release-create`, skill `ado-release`).
- A secret is never put into an input on the command line; it stays a variable (`$(Name)`) the step reads.
- Azure DevOps refuses the write when someone changed the definition or the task group after `ado` read it: read it again and run the command again. A release has no such check: change one release only when no one else is changing it.
- For a task group, `--check` names who uses it. When it says it could not tell, or that it read only part of the list, say so to the user: do not present it as "no one".
