---
name: generic-test-guide
description: 'In a test task: write TEST-GUIDE.md from a written-back development task (what to run in the first environment after DEV, with expected results and what to send back) for the user to read on the task board, then judge the results the user brings and record them in TEST/, LOG.md, TASK.md and TODO.md. Use in a task of kind test, or when the user says test guide, test plan, start testing, IST, or here are the test results. Keywords: testing, test guide, test results, after PR.'
argument-hint: 'The development task to test, or nothing for the latest written-back one'
type: workflow
specificTo: generic
board-opens: reply
board-place: task
board-label: 'Write the test guide'
board-group: task
board-order: 6
---

# Test guide: from a written-back change to judged results

By default the agent runs nothing in the environments: the user does. This skill writes what is to be run, hands it over, and when the results come back, judges them against the criteria written before, and records them. An environment the agent can reach through a listed outside system (`harness tools check`: reachable) may be run by the agent itself, but only once the user lets it: see [Running an environment yourself](./references/agent-run.md). The work is a task of kind `test` of its own; this skill does not open it (after a promote, the development task puts its card: [harness-task-fork](../harness-task-fork/SKILL.md)).

## When to Use This Skill

- In a task of kind `test`, usually forked from a development task after its promote.
- The user asks for test instructions or a test plan, or brings test results.

**Who starts it: auto**, in a task of kind `test`. In any other task, write no guide: tell the user in one line that tests go in a test task of their own.

## Step-by-Step Workflows

1. **Read the development task's material.** Forked: `REF/from-<dev task>/FORK.md` first, then the files [harness-task-fork](../harness-task-fork/SKILL.md) lists for dev → test. Not forked (the user named the development task): the same files in that task's folder, read only. Give this task the same domains as the development task (`harness task set-domain`).
2. **Collect what is known about each environment.** Read `architecture.md` of the domains and `harness skill list --domain <d>`, and look at `harness connections`. The knowledge base does not hold the state of an environment; what these do not state is **UNKNOWN**: write that word, never a host, job name, schedule, account or path from memory. Ask the user once for all the unknowns together.
3. **Write `REQ.md` and `TODO.md`.** REQ: what is tested (from the development task's requirement: its `[A…]` items are what is shown after the write-back), the environments, "done" = the pass criteria of every environment that has a `## <ENV>` heading met. TODO: per environment four items: guide written, results received, results judged, files updated. The optional section has none. Do not fill the confirmation line of `REQ.md`.
4. **Write `TEST-GUIDE.md`** at the root of the task folder, from [the template](./templates/TEST-GUIDE.md). The user reads it on their own, so it must be complete without you. It has one environment, `## IST` (the first after DEV), unless the user asks for more (one `## <ENV>` heading each, in order). The users' own test goes under `## Optional: UAT`: the user runs it if they want, and it is not a step of the task. Under each environment's heading, `Runner: agent` or `Runner: person`: propose `agent` only for an environment whose systems are listed and reachable (`harness tools check`) and whose steps are commands you can run in the terminal; otherwise `person`. It is a proposal: the user decides on the Test tab. Every step is one action with its exact command or job name taken from the diff. Put each command, query or script in a fenced code block under its step, not in the sentence: the task page puts a Copy button on every block, and the user pastes it into a terminal or a client. Every check has an expected result with a number or a query. Pass criteria are written now, not after the results.
5. **Hand over one environment at a time**, in the order of the guide: `harness task handoff tests --env IST`. The board then says the task waits for the user's test results. Say what to send back, and stop. An environment the user let you run (the task's next step names it, or `harness task status` does) is not handed over: run it as [agent-run.md](./references/agent-run.md) says.
6. **When the user brings results**, follow [Handling the results](./references/results.md): you judge each criterion, and `harness task test record` writes the results file, the verdict and the status files.

## Gotchas

- **Never say a test passed without results.** A guide is not a result. What counts is what the user gave, or, for an environment the user let you run, what the commands returned, saved whole. A result you remember but did not save is not a result.
- **Do not invent environment facts.** An unknown host in a guide sends the user to a wrong system. Write UNKNOWN and ask.
- **You run an environment only after the user let you.** `Runner: agent` in the guide is your proposal; the grant is the user's click on the Test tab. Without it the gate stops your calls and `--run-by agent` is refused. Never ask for the grant as a condition of going on: offer it once and hand over otherwise.
- **DEV is not in the guide, unless the user asks to test it again.** By default, what the development task ran there is in its plan's line `Self-test on DEV:` and its `RUNS/DEV/` (in `REF/from-<dev task>/` when forked). When the user asks for DEV, add `## DEV` before `## IST` without arguing: it is a step like the others. An older guide with `## DEV`, `## IST`, `## UAT` still works: each heading is a step.
- **The optional section does not hold the delivery.** `## Optional: UAT` is not a step: `task test record` refuses it and the task can be delivered without it. When the user says they will run it, or brings its results, rename the heading to `## UAT` (add its `Runner:` line); then it is a step like the others.
- **Hand over one environment at a time.** The next starts after the one before passes.
- **The board says "waits for your test results" until `harness task test record` runs** (it clears the handoff of that environment). If you must ask the user something first, run `harness task handoff clear` yourself.
- **A defect's status is not yours to set.** You write it `[open]`; `harness task defects sync` marks it `[fixed]` when the results of its environment say PASS (the handoff runs it too). A heading not in the form `## D<n> [open] <environment>: <title>` has no status the board can read.
- **No plan, no `DEV/`.** A test task has no `PLAN.md`, and the board asks for none. A next step that says to write one, or to wait for its approval, does not hold here: go on with this skill. A script you run in an environment, a write too (test data, a clean-up, a stopgap), goes in `TEST/scripts/<name>.<ext>`, and the guide's step names it. The gate judges each run like any call: it passes because the user let you run that environment, opened the connection, or approves the call. Save what it printed as step 3 of [agent-run.md](./references/agent-run.md) says.
- **A stopgap is not the fix.** When a piece the change needs is missing in an environment (an object left out of the database project, so the pipeline never deployed it), that is a defect: write it in `TEST/defects.md` as for a FAIL. When the user tells you to put it there by hand meanwhile, do it only in the environment they named, from `TEST/scripts/`, save the run, and say in the defect that this environment now differs from the repository until the fix is written back.
- **This task writes no repository.** A failed test is not fixed here: write `TEST/defects.md` (from [the template](./templates/defects.md)), sync, put the fix task's card that the output of `task test record` gives, and stop. Ask nothing about the card. Do not copy code into this task.
- **What you learn about an environment stays in this task** (`TEST-GUIDE.md`, the results). The knowledge base has no place for the state of an environment.
- **The user's results are theirs.** `given.txt` holds them as given; the script copies them whole into the results file. Your judgement is the rows, beside them, not over them. Never write `results-*.md` or `summary.md` by hand.

## Troubleshooting

| Issue | Solution |
|-------|----------|
| No development task has a finished write-back | The user may have committed by hand. Ask for the PR branch and the task, and write the guide from `CHANGES.diff` or the PR diff the user gives |
| The guide needs data or accounts nobody wrote down | Mark UNKNOWN, ask once, and say in `TASK.md` what blocks |
| The user ran something other than the guide | Record what they ran. Judge only what the criteria cover, and mark the rest NEEDS MORE |
