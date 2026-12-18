---
name: harness-who-does-it
description: 'Before a larger piece of work, decide who does it: you, a read-only reader subagent (mapper) for a lot of reading, a worker subagent for plan steps, or a new task you propose for the person to start. Use when you are about to read many files or logs for a conclusion, do several independent plan steps, or the work is really another task (own requirement, other repository, next stage). Keywords: parallel, subagent, mapper, worker, split the work, propose a task, new task, delegate.'
user-invocable: false
type: workflow
specificTo: generic
---

# Who does this piece of work

Decide this before you start a larger piece of work. The default is to do it yourself. Hand it out only for a reason: to keep your own context clean, to work in parallel, or because the work is not part of this task at all.

## When to Use This Skill

**Who starts it: auto.** Load it yourself when you are about to:

- read many files, logs or knowledge base pages and need only a conclusion;
- do several steps of an approved plan that touch different files;
- do work that has its own requirement and its own acceptance, or belongs to another repository or environment, or is the next stage after this task.

The person never has to name this skill. Not for small work: reading three to five files or changing one file is yours.

## The table

| Who | Use when | Needs |
| --- | --- | --- |
| **You yourself** (default) | The work is small; it needs the conversation so far; you must ask the person; the parts depend on each other | Nothing |
| **`mapper`** (reader, read only) | Much reading, only a conclusion, no file changes; the work cuts into parts that do not need each other. Works before a plan is approved | The task's Parallel subagents switch is on (2 or 3), or autorun is on |
| **`worker`** (can change files) | The plan is approved and `TODO.md` has independent steps that change different files. Your choice with the switch on; every step under autorun | The switch is on (or autorun), a `TODO.md` step for each call, and a chat on a Claude model |
| **`reviewer`** | You finished and want the work checked | Checks are on and a round is open. Unchanged: see [agents.instructions.md](../../instructions/agents.instructions.md) |
| **A proposed new task** | The work has its own requirement and needs its own approval, checks and report; or it belongs to another repository or environment; or it is the next thing after this task | The person presses Start on the card |

The rule in one line: **read only and a conclusion: mapper; change files or do steps: worker; its own requirement and acceptance: a new task.**

Examples: checking three possible causes of a failure, or reading five modules before a plan: mappers. Three tables that each need one change, each with its own test: workers. A second bug found during an RCA, or the test task after development: a new task.

## The limit

The Parallel subagents switch of the task (`harness task subagents status` shows it as `workers`) is one number N: 1 is off, 2 or 3 is on. While it is on, at most N mappers and workers run at the same time, counted together, in any mix. With autorun on and the switch off, one runs at a time. The reviewer does not count. The task's Credits limit stops every subagent call when it is reached (when Copilot's record of the spend cannot be read, it stops nothing). When a call is refused, the reason says why and what to do: follow it.

When the switch is off (N is 1) and autorun is off, you may not call a mapper or a worker, not even one. Do the work yourself in order. If parallel work would clearly help, say in one line that switching Parallel subagents on in the task's Subagents window would help, and that it costs roughly several times the usage. Do not ask more than once and do not switch it on yourself: only the person can.

## Step-by-Step Workflows

### A. Reading work for mappers

1. Check it is worth it. All must hold: no part needs another part's conclusion; each part needs a lot of reading (dozens of files, a large module, a batch of logs); you need only a summary of each part. If one fails, do it yourself in order.
2. Cut the work into parts. Each part has its own question and its own scope (files or folders), and the scopes do not overlap. Use no more parts than the limit allows at once, and as few as will do. If you have more parts than N, send the first N, wait, then send the next.
3. Write one brief for each part from the [brief template](templates/brief.md). A mapper cannot see your conversation, so the brief must stand by itself: question, scope, what to hand in, line limit.
4. Call all the mappers of one round in the same reply. Only then do they run in parallel. If the hook refuses a call, do what the reason says; do not retry with another subagent.
5. Do not read the same files yourself while they run. Wait for the summaries.

### B. Merge the summaries

- Read every summary. A conclusion needs a source (path and line); mark one without a source as "not verified".
- When two summaries contradict each other, write down both sides, then read those lines yourself and judge. Do not pick the one you like.
- When a mapper says "Brief lacks" or "Not found", tell the person which part is missing and let them decide whether to run it again.
- Draw the final conclusion yourself. A mapper sees one part only.
- Give the person the conclusions first, then the key points and sources of each part, then what was not found and what is not sure. In a task, write it into the task folder (for example `RESEARCH.md` or `RCA.md`) and update `TASK.md`.

### C. Workers

With the switch on and autorun off, a step is yours to give or to keep. Give steps whose files and results do not depend on each other to workers, do a step yourself, or do your own step while workers run; never a step a worker has. The reasons to keep a step: it needs the conversation so far, it depends on another step, or it is too small to brief. Before the first step, write one line in `LOG.md`: `Who does it: <self | N workers | both>: <why>`. With autorun on you do no step yourself: skill `harness-autorun`.

For the calls, follow [Parallel workers](../harness-autorun/SKILL.md#parallel-workers) of the skill `harness-autorun` (its bullets hold with autorun off too) and [agents.instructions.md](../../instructions/agents.instructions.md): each call starts with the step's whole line from `TODO.md`, steps whose `(files: ...)` overlap never run together, and you tick the step and write the `LOG.md` line when its worker replies. Pass the step's own `(model: x)` as the `model` of the call; for a step with none, leave `model` out: the hook puts in the one the board picks from the task's brain level (the model of this chat does not limit it).

With autorun off, a worker's reply with `REFUSED: <command> | <why>` for a command that needs the user's approval: run that same command yourself, once. A worker is never given a card, so the card is then yours and the user can approve it; do not call a worker again for it.

### D. Propose a new task

1. Choose a short name and the kind (`dev`, `fix`, `test`, `design`, `rca`, `kb`, `other`): a small defect of something that exists is `fix`; new behaviour is `dev`; a cause to find is `rca`.
2. Write the first message as the person would give it: what to do, where, and what done means, with the facts the new task needs. It must make sense with no other context.
3. Run:

   `harness task propose <name> --kind <kind> --text "<first message>" [--why "<one sentence: why a new task>"] [--from <this task>] --session-id <id>`

   The session id is at the top of the prompt rules. Use `--from <this task>` when the new task should start from this task's conclusions (they are copied into the new task's `REF/from-<this task>/`, as `harness-task-fork` does); leave it out when the new task is independent.
4. The person gets a card on the board with Start and Dismiss. **Never start the task yourself.** When the person asked in chat for a new task, still propose it.
5. Tell the person in one or two sentences what you proposed and why. If they dismiss it, you will see that on your next turn: do not propose the same task again.
6. If the board is not running, the card waits: the person sees it when the board runs. Tell them in one line what you proposed; do not wait for it.

## Gotchas

- **A mapper cannot fix anything.** It has no edit tools and no terminal. Do not ask it to "fix it while you are there"; it will report instead, and you decide what to change.
- **One worker, one step.** Do not give a worker a list of steps, and do not send two workers to steps that share a file.
- **Do not split work that needs one shared understanding**, such as the parts of one design. Each part goes its own way and they do not fit.
- **A mapper's summary is not fact.** For a key conclusion, check the cited lines yourself.
- **Do not get around the limit with several rounds.** When the Credits limit refuses calls, finish with the summaries you have.
- **The test task after a development task's promote follows [harness-task-fork](../harness-task-fork/SKILL.md)**: one card, at once, with `--from`.
- **Do not propose what is only the next step of this task.** A new task is for work with its own requirement; a step of the plan stays in `TODO.md`.
- **Cost:** every subagent is its own session and reads the material from the start. By experience several agents cost several times what one costs. The more you send, the more it costs.

## Troubleshooting

| Issue | Solution |
| --- | --- |
| Refused because the Credits limit is reached | Finish with what you have; tell the person what is missing |
| A worker call fails or never runs | Workers are Claude agents: the chat must run on a Claude model. Outside autorun, do the step yourself and tell the person; in autorun, follow the skill `harness-autorun` |
| The mappers run one after another | Send all the calls of a round in the same reply |
| A mapper did not run and gave no error | The platform does not run it when its model is a class above the main model. Tell the person to change the main model, or the `model` in `mapper.agent.md` |
| The summaries fill your context | Give a line limit in each brief; cut finer next time |
| `harness task propose` says the name exists | Choose another name, or tell the person the task already exists |
