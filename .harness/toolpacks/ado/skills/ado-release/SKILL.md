---
name: ado-release
description: 'Read Azure DevOps classic releases with the ado program: definitions and their stages, the latest releases, the state of each environment, who a stage waits for, task logs and tests; create a release, change one release''s variables, or deploy it when the user asks. Use when the user asks whether a release went out, which environment is stuck or failed, what is deployed where, or to create, change or deploy one. Keywords: release, deployment, stage, environment status, release log, approval, create release, release variables, deploy.'
type: unit
specificTo: generic
---

# Classic releases with `ado`

Find the connection first: `harness connections find <words>` (system and environment). If two fit, ask the user which; never guess.

**Do not use `az rest`, `az pipelines release` or `az devops`, and do not install any extension**: use `ado`.

## When to Use This Skill

- "Did release 52 reach IST?", "which stage failed?", "who is the release waiting for?".
- The user asks to deploy a release to an environment.

## Step-by-Step Workflows

0. `harness kb cicd <definition>` first: when the pipeline was learned, it says what each step does and deploys, how the stages differ, and whether a step may run again. The user wants a pipeline learned, or a learned one refreshed: skill `ado-release-learn`. Go on with `ado` for what it does not say and for the live state.
1. Not sure of the definition's name: `ado release-defs --name <part>`. `ado release-def <definition>` shows its artifacts, its stages in order, what starts each, the approvers, the steps of each stage (task groups unfolded; `--inputs` adds each step's inputs), the variables (names; `--values` for the values) and the variable groups.
   - A large definition (many stages, long scripts): `ado release-steps <definition>` gives one overview where stages with the same steps are folded ("the same as DEV", or the few differences); then `--stage <stage>` for one stage's steps, and `--stage <stage> --step '#N'` for one step whole (its script, its inputs). `--stage <stage> --files` lists the files each step names, to find them in the repository. Step numbers `#N` are the same in every `ado` command.
   - How its releases went over time: `ado release-history <definition>` (per stage: attempts, failures, the median time, the step that fails most), and `ado release-history <definition> --stage <stage>` (per step: runs, failures with their error line, whether a rerun got through).
2. `ado releases <definition> --top 5`: each release with each environment's state (DEV:succeeded IST:rejected …).
3. `ado release <id>`: its artifacts, each environment, who it waits for (a pending approval), every task with its state and time, and the errors of a failed one.
4. A failed stage: load the skill `ado-release-triage`; it goes from the failed step to the cause. A quick look: `ado release-why <id> [--env <name>]` (the attempts, the failed step, its log made short against the last good one). More of one log: `ado release-log <id> --env <name> --task <name> --lines A-B` or `--grep <word>`. Tests the release ran: `ado release-tests <id> [--env <name>]`.
5. Say plainly which environment, what failed, and the error line; a login or permission error on an environment is the environment's, not the code's. A value the stage used may come from a variable group: `ado vargroup <name>`.
6. Only when the user asks, each held for the person's approval (run it, and do as the hold says: tell the user what waits, wait for the answer, and once it is approved run the line the wait gives you, `harness run <handle>`, alone):
   - Create a release: `ado release-create <definition> [--artifact <alias>=<build number>] [--var NAME=VALUE] [--start <stage> ...] [--description "..."]`. No stage starts unless named with `--start`; a named stage starts with the release or after the named stages it follows, else at once. Name every stage the user wants run, and only those. Without `--artifact` the definition's default version is taken. Only a variable the definition lets a release set can be given.
   - Change one release before a stage is deployed: `ado release-set <release> [--env <stage>] --var NAME=VALUE`, or `--description "..."`. Without `--env` it changes the release's own variables. A stage that is deploying cannot be changed.
   - Deploy a stage: `ado deploy <release> --env <name> [--var NAME=VALUE]` (`--var` sets a variable for this deployment only).
   `ado` lists the stage, artifact and variable names when yours is wrong.
7. **A long one**: a release you start, a stage you deploy, or one that already runs, that may take long, goes to the job watch, never to a loop of your own: `harness job watch --label "<short name>" --probe "ado release <id>" --done "<words of the end>" --fail "<words of failure>" --expect 30m --job "<release definition name>"`. Run the read once first and see which words it prints for this release's state (`succeeded`, `rejected`, `canceled`); it must name **this** release and print while it runs. `--job` is the fixed name of the release definition, never the release number: the harness then remembers how long it runs and tells you next time (without it nothing is kept). For one a person already started, read the id and the start time first (`ado release <id>`), and give how long it has run so far with `--ran 25m`. The answer says whether to wait or to end your turn; the board wakes you once, with the result.

## Gotchas

- Approving a stage is the approver's, in Azure DevOps: `ado` cannot, and you do not.
- An environment that is `inProgress` cannot be deployed again.
- Never print a whole long log into the chat: `--grep` and `--tail` (default: the last 200 lines), `--out` keeps it whole.
- A secret variable's value is never given and never set on a command line; do not ask the user for it.
- Which agent ran a stage, or why a stage waits for an agent: `ado pool <pool>` (agents online, busy, offline).
