---
name: generic-test-guide
description: 'In a test task: write TEST-GUIDE.md from a written-back development task (a few cases for the first environment after DEV, each with its command and expected result), run the cases yourself through the listed systems, record the results in TEST/, and hand to the user only the cases you cannot run. Use in a task of kind test, or when the user says test guide, test plan, start testing, IST, skip this case, or here are the test results. Keywords: testing, test guide, test cases, test results, after PR.'
argument-hint: 'The development task to test, or nothing for the latest written-back one'
type: workflow
specificTo: generic
board-opens: reply
board-place: task
board-label: 'Test it'
board-group: task
board-order: 6
---

# Test: write the guide, run it, record what came back

You write one guide, `TEST-GUIDE.md`, and you run it. The user may run it too: it must be complete without you. Nothing is confirmed first: a test task has no `REQ.md`, no plan and no `DEV/`. Write the guide and start. This skill does not open the task (after a promote, the development task puts its card: [harness-task-fork](../harness-task-fork/SKILL.md)).

**Who starts it: auto**, in a task of kind `test`. In any other task, write no guide: tell the user in one line that tests go in a test task of their own.

## Step-by-Step Workflows

1. **Read the development task's material.** Forked: `REF/from-<dev task>/FORK.md` first, then the files [harness-task-fork](../harness-task-fork/SKILL.md) lists for dev → test. Not forked: the same files in that task's folder, read only. Give this task the same domains (`harness task set-domain`).
2. **Collect what is known about the environment.** `architecture.md` of the domains, `harness skill list --domain <d>`, `harness connections`, `harness tools check`. What these do not state is **UNKNOWN**: write that word, never a host, job name, account or path from memory. Ask the user once for all the unknowns that stop a case; go on with the cases they do not stop.
3. **Write `TEST-GUIDE.md`** at the root of the task folder, from [the template](./templates/TEST-GUIDE.md), and `TODO.md` (per environment: guide written, cases run, results recorded). One environment, `## IST` (the first after DEV), unless the user asks for another (one `## <ENV>` heading each, in order; DEV too, without arguing). **Write the guide before you run anything**, a check script too, and never in one command with a run: an expectation written after the output is worth nothing.
   - **Few cases, in this order**: main (one per acceptance item of the development task: the change does what was asked); regression (one: what worked before and stands next to the change); failure (one: what the change is expected to refuse or report). At most one edge case, and only when the diff shows a branch for it. That is the whole count: a change with two acceptance items has four cases. Each of the three kinds has its case; when one cannot exist (nothing is refused), say so under `## Not tested`.
   - **What you thought of and left out goes under `## Not tested`**, one line each with the reason. The user reads that list and says which to add. Do not run them on your own.
   - Every case is one action with its exact command, query or job name from the diff, in a fenced block, and one expected result with a number or an observable fact. The expectation is written now, never after the output.
   - A case you cannot run (no listed system reaches it, it needs an account or a screen you do not have) carries the line `Run by: you`.
4. **Run the cases yourself**, in the order written, as [Running a case](#running-a-case) says. Do not wait for the user between cases. A failed case does not stop the others: run every case you can, except one that builds on the failed one (its row is NEEDS MORE).
5. **Record the environment**: one row per case, then what `next` says ([results.md](./references/results.md)).
6. **Hand over only what is the user's.** When cases with `Run by: you` are left, or a call waits for the user: `harness task handoff tests --env <ENV>`, say in the chat which cases and what to bring back, and stop. When the user brings results, [results.md](./references/results.md).

## Running a case

1. Once per environment, `harness tools check`: the system must be `reachable`. If it is not, tell the user the `launch` sentence it prints and mark its cases `Run by: you`. Do not look for another way in.
2. Run the exact command of the guide in the terminal. The gate judges every call: a read runs; a write, a procedure or a job is held for the user (their card: this call once, or the connection opened for this task). A held call is not retried another way and not reworded: go on with the cases that only read, record (the held case is a NEEDS MORE row, evidence `waits for the user's leave`), say which call waits, and stop. After the user lets it through, run the same call yourself and record again.
3. Save what came back in `TEST/steps-<ENV>.md`, one section per case, in the order run:

   ````
   ## <the case's name>

   <one sentence: what the output shows>

   ```command
   <the whole command, exactly as run>
   ```

   ```output
   <what it printed, whole>
   ```
   ````

   No shortening, no reformatting. A long output goes whole to `TEST/runs/<ENV>/case-<n>.txt`; the section gives its first lines and the count. A result you did not save does not exist.
4. A script you need (test data, a clean-up) goes in `TEST/scripts/<name>.<ext>` and the case names it. Clean up as the guide's "Clean up" says: a clean-up is a write too.

## When the user says to skip

- **Cases** ("not the regression one", "no edge cases"): move each from `### Cases` to `## Not tested` with `skipped, the user said so` and their reason if they gave one. Change nothing else in the guide. Judge the environment on the cases left. Say in one line what you moved.
- **A case from `## Not tested` they want**: move it to `### Cases`, write its command and expectation, run it, and record the environment again (a new run).
- **A whole environment** ("not IST this time"): run nothing there and do not hand it over (handed over already: `harness task handoff clear`). `harness task deliver --summary "<text>" --skipped "<ENV>: <why>"`; the summary says it was skipped on their word.
- Never skip on your own, and never record a skipped case as a run.

## Gotchas

- **Never say a case passed without a saved output or the user's results.** A guide is not a result.
- **Do not change an expectation to fit what came back.** A wrong expectation is said to the user, with the output, and the row is NEEDS MORE.
- **A `## <Word>` heading is an environment the company has** (IST, QAT, UAT), never one you make up (`LOCAL`, `STATIC`) and never a category. A check that only reads files on this computer is a case of `## IST` like the others: you run it; the cases that need the server are `Run by: you` when you cannot reach it.
- **`## Optional: UAT` is not a step**: `task test record` refuses it and the task is delivered without it. When the user will run it or brings its results, rename the heading to `## UAT`.
- **This task writes no repository.** A failed case is not fixed here: write `TEST/defects.md` (from [the template](./templates/defects.md)), sync, put the fix task's card that the output of `task test record` gives, and stop. Always `[open]`: `harness task defects sync` sets `[fixed]`.
- **A stopgap is not the fix.** A piece the change needs is missing in an environment: that is a defect. When the user tells you to put it there by hand meanwhile, do it only in the environment they named, from `TEST/scripts/`, save the run, and say in the defect that this environment now differs from the repository.
- **What you learn about an environment stays in this task.** The knowledge base has no place for the state of an environment.
- **Never write `TEST/results-*.md` or `TEST/summary.md` by hand.** The script writes them; the user's results in `given.txt` are theirs, whole.

## Troubleshooting

| Issue | Solution |
|-------|----------|
| No development task has a finished write-back | Ask for the PR branch and the task, and write the guide from `CHANGES.diff` or the PR diff the user gives |
| Every case is `Run by: you` (no listed system reaches the environment) | Hand the environment over at once; the guide is then the user's instructions |
| The user ran something other than the guide | Record what they ran. Judge only what the cases cover; the rest is NEEDS MORE |
