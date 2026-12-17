---
name: ado-pipeline-triage
description: 'Find why an Azure DevOps pipeline run failed with the ado program: the latest runs, the stage, job and task tree, the failed task with its errors and log, the failed tests, the commits the run built, who an approval waits for, then the cause in the code; also start, cancel or retry a run when the user asks. Use when the user asks why a build or pipeline is red, which step or test failed, what changed since the last green run, or to run a pipeline. Keywords: build failed, pipeline red, failed step, failed test, build log, RCA of a build, waiting for approval, environment, queue a run, retry.'
type: workflow
specificTo: generic
---

# Why a pipeline run failed

Find the connection first: `harness connections find <words>` (system and environment). If two fit, ask the user which; never guess.

**Do not use `az rest`, `az pipelines` or `az devops`, and do not install any extension**: use `ado`. Reads run without asking.

## When to Use This Skill

- "Why is <pipeline> red?", "which step failed in run 901?", "which test failed?", "what changed since the last green run?".
- A task of kind `rca` about a failed run.
- The user asks to start, cancel or retry a run (a person's call, see the last step).

## Step-by-Step Workflows

1. **Find the run.** `ado runs <pipeline> --top 5` (name or id; `--branch main`, `--result failed`; `ado pipelines --name <part>` when unsure of the name). Take the failed one the user means, else the latest failed. `ado pipeline <pipeline>` shows its repository, YAML file, parameters and variables; `--yaml` prints the YAML file itself.
2. **See the tree.** `ado run <run>`: every stage, job and task with ✓ / ✗, time, and the first error of a failed one; a stage held by an approval says who it waits for. A run that waits: `ado approvals` lists the approvals that wait; `ado environment <name>` shows the environment's approvals and checks and its latest deployments.
3. **Read why.** `ado why <run> --out .workspace/sandbox/tasks/<task>/RUNS/ADO`: each failed task, its errors, and its log made short: `+` marks a line that the log of the last good run of the branch does not have, `~` one that is there with other numbers; lines "over the limit" were not shown, read them with `ado log <run> <log> --lines A-B`. The whole logs are kept in that folder. Record it as evidence (skill `generic-evidence-run`) and cite it. A test failure: `ado tests <run>` (failed cases with their messages; `--stack` adds traces).
4. **Go to the cause.** `ado changes <run>` lists the commits and work items the run built; the run names its commit (`commit` in `ado run`). Compare with the last green run (`ado runs <pipeline> --result succeeded`). Find the file and line the error names in the target repository and the knowledge base; say what changed and why it breaks.
5. **Say it plainly**: the failed step or test, the error line, the cause in the code, and what would fix it. When a fix in the code is needed and the user agrees, the task becomes a development task (`harness task upgrade --kind dev`).
6. **Only when the user asks to run something**: `ado queue <pipeline> --branch B --param K=V --var K=V`, `ado cancel <run>`, `ado retry <run> [--stage S]`. Each is held like a write: run the command, and do as the hold says (tell the user what it will do, wait for the answer, and once it is approved run the line the wait gives you, `harness run <handle>`, alone). `ado queue` checks parameter names and allowed values against the pipeline's YAML.
7. **A long one**: a run you queue, or one that already runs, that may take long, goes to the job watch, never to a loop of your own: `harness job watch --label "<short name>" --probe "ado run <run>" --done "<words of the end>" --fail "<words of failure>" --expect 30m --job "<pipeline name>"`. Run the read once first and see which words it prints for this run's state (`succeeded`, `failed`, `canceled`); it must name **this** run and print while it runs. `--job` is the fixed name of the pipeline, never the run number: the harness then remembers how long it runs and tells you next time (without it nothing is kept). For one a person already started, read the id and the start time first (`ado run <run>`), and give how long it has run so far with `--ran 25m`. The answer says whether to wait or to end your turn; the board wakes you once, with the result.

## Gotchas

- One failed task is often the effect of an earlier one: read the first ✗ in the tree, not the last.
- `ado log <run> <log> --grep <word> --tail 200` reads more of one log (default: the last 200 lines); never print a whole long log into the chat. `ado why <run> --json` gives the same facts as JSON.
- `ado artifacts <run>` lists what a run published; it does not download.
- A variable that comes from a variable group: `ado vargroup <name>` (names; `--values` for the values that are not secret).
- Approving a stage is the approver's, in Azure DevOps: `ado` cannot, and you do not.
- A run that stays queued: `ado pool <pool>` shows which agents are online, busy (with what) or offline.
- A retry of a stage re-runs the same run; a retry of a run starts a new run on the same commit.
