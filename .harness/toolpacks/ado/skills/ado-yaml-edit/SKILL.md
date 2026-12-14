---
name: ado-yaml-edit
description: 'Change an Azure DevOps YAML pipeline: find the file and the templates a step is in, add, change, move, switch off or delete a step, job or stage there, let Azure DevOps check the file without a run, and bring it into the repository with a pull request. Use when the user asks to edit a YAML pipeline, add a task or a script step to a build, or change azure-pipelines.yml. Keywords: edit YAML pipeline, azure-pipelines.yml, add step, add task, template, stage, job, validate pipeline, expanded YAML.'
type: workflow
specificTo: generic
---

# Changing a YAML pipeline

Find the connection first: `harness connections find <words>` (system and environment). If two fit, ask the user which; never guess. With more than one connection, give it as `ado --conn <name> pipeline ...`.

A YAML pipeline is a file in a repository. It is changed like any other code: in a task, with a plan, written back with a pull request. `ado` has no command that writes it.

## When to Use This Skill

- "Add a step to the build of orders", "run the tests before the publish", "delete the old copy step", and the pipeline is a YAML one.
- Not a classic pipeline (its steps are in Azure DevOps): skill `ado-release-edit`. `ado pipeline <name>` tells them apart: a YAML pipeline has a file after `yaml`, a classic one has `-`.

## Step-by-Step Workflows

1. **Find the file.** `ado pipeline <name>` gives the repository, the default branch, the YAML file and the runtime parameters. `ado pipeline <name> --yaml` prints the file as it is on that branch.
2. **Find where the step really is.** The file may only name templates (`template: steps/load.yml`, `extends:`). A path without `@` is in the same repository, read from the folder of the file that names it (from the root when it starts with `/`). One with `@name` is in the repository that `resources.repositories` gives that name. `resources.repositories` also gives its `ref`: that branch is read, not the default one. Read the templates in the target repository (or fetch them into the task), and follow the names until you have the file that holds the step. A step's name is its `displayName`; when the user's words fit more than one step, ask, naming them.
3. **See who else uses it.** Search the repository for the template's file name: a template changes every pipeline that names it. When others than the one asked for use it, **stop and ask**: change it for all of them, or add a parameter to the template (off by default) that only this pipeline switches on. Say which pipelines they are, and whether a path the new step needs exists for each.
4. **Change the file in the task**, as the task's rules say for any file of a target repository. Change only the lines that are asked for, and keep the comments, the order and the indentation.
   - A new step is written like a step that is already there: the same task and version, then the inputs that differ.
   - "Not for now", "switch it off": `enabled: false` on the step (on a job or a stage: `condition: false`). Delete the lines only when the user says delete or remove; "take it out", "get rid of it": ask which of the two.
   - Before you move or delete a step, search for its `name:`: later steps may read its output (`$(name.variable)`, `outputs['name.variable']`), and jobs and stages are named in `dependsOn`.
   - A secret is never written into the file: it is a secret variable, passed with `env:`.
5. **Let Azure DevOps check it**, with the pipeline's own file, not a template:
   `ado yaml-check <name> --file <the changed file in the task> [--branch <branch>] [--param name=value]`
   It makes no run. It says the line and column of a fault, or shows what the change does to the expanded YAML. Read that difference: it must show the change that was asked for and nothing else.
   - It sends the one file only. Templates are read from the branch on the server, so a changed template is **not** checked yet: say so, and do the check of step 6.
   - "Nothing in what Azure DevOps expands has changed" after a real change means that the line is in a part that this pipeline does not use, or that the change is in a template.
   - A valid file is not a run that works: a wrong path or a failing script shows only in a run.
6. **Write it back** as the task does, with a feature branch. When a template changed, and the branch is pushed: `ado yaml-check <pipeline> --branch <feature branch>` (no `--file`) for each pipeline that uses it; it compares the branch with the default one. Then the pull request: skill `ado-pr`. A pipeline whose trigger holds the target branch runs after the merge; say which one.
7. **Only when the user asks for a run**: `ado queue <name> --branch <feature branch>`. It waits for the person's approval. A pipeline that also deploys will deploy from that branch: say so before you ask.

## Gotchas

- A change reaches only the branches that hold it. An old release branch keeps its old pipeline.
- `azure-pipelines.yml` in a repository is not always in use. The file that counts is the one `ado pipeline` shows.
- Variable groups, approvals, service connections and schedules set on the web page are not in the file: `ado environment`, `ado vargroup` read them, a person changes them.
