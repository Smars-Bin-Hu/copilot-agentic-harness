# ado: a classic release definition, read in parts and into the knowledge base

Code in `lib/ado_defview.py` and `lib/ado_skeleton.py` (not in `bin/`: every file there is a program on the agent's PATH). Tests: `.harness/tests/test_ado_defview.py`, `test_ado_skeleton.py`. Skill: `ado-release-learn`.

## Reading a large definition: `ado release-steps`

`ado release-def --inputs` prints every step of every stage, each input cut at 160 characters. For a definition of many stages that is thousands of lines saying nearly the same several times, and an inline script is never whole. `ado release-steps` reads the same definition in parts. It only reads, and it never prints a variable's value.

```text
ado release-steps <definition>                              an overview: per stage how it starts, who approves, how many steps
ado release-steps <definition> --stage S [--all] [--inputs]  the steps of one stage, numbered per job (#N)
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

## A definition into the knowledge base: `ado release-skeleton`

```text
ado release-skeleton <definition> --out .workspace/sandbox/tasks/<task>/DEV/<knowledge base>/cicd
```

Writes the files of the knowledge base's `cicd/` folder ([their form](../../contracts/kb/cicd.md)) that the definition can fill: `pipeline.json` (artifacts, stages, how the stages differ, names of variables), `steps.jsonl` (a line per step, with the files it names), `_snapshots/<pipeline>.json`, and the pipeline's lines in `index.jsonl` and `shared.jsonl`. For each stage it also writes the server it deploys to (`servers`), when the stage's own variables, its variable groups or the inputs of its steps name exactly one server that a system of the knowledge base registers; several, or none, are listed for the reader to settle. It writes no other variable value, no input and no script, and only into a task's `DEV/`, once the plan of the task is approved. The skill `ado-release-learn` goes through the whole learning.

What a step does, what it changes and whether it may run twice is left to write; `harness kb check --path <the folder>` names what is open. Run again after the definition changed: a step that is the same keeps its line, a step that changed or got another name keeps its text and gets `check`, an error of `kb check` until somebody read it again. What was written about a step that is gone is printed, not lost. The folder stays the same when the definition is renamed.
