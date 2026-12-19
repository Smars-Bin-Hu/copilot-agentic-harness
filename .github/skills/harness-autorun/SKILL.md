---
name: harness-autorun
description: 'autorun (beta): the default agent only schedules: a worker does one TODO step per call, the work is checked at checkpoints, a step it cannot settle is parked as [?] with its question in QUESTIONS.md, and when no step can move, all open questions are asked at once. This skill takes the user through getting ready and switching autorun on, and sets the scheduling rules while it runs. Use only when the user clearly types /harness-autorun; an agent must not call it by itself. Keywords: autorun, unattended, run to the end, keep going, no need to watch.'
argument-hint: 'Task name (optional; the current task by default)'
disable-model-invocation: true
type: workflow
specificTo: generic
board-opens: reply
board-place: task
board-label: 'Prepare autorun'
board-group: task
board-order: 7
---

# autorun: working down the list (beta)

Autorun is a mode of a task. The default agent does not do the steps itself: it calls the `worker` once per step of `TODO.md`, ticks the step, and goes on. A step that cannot be settled is parked (`[?]`) with its question in `QUESTIONS.md`, and the run goes on with the next one. The work is checked at the checkpoints of the plan. When no step can move, all open questions are asked at once.

It hands over control, so only the user can switch it on: the Subagents window of the task page or the super agent's card of the board (`harness task autorun on --main-model M --worker-model W --compact N` is the same thing in a terminal, for the person only). No code is typed. The three picks are the model of the chat that schedules, the model of the worker, and the percent of the chat window at which the board compacts the chat. With Harness cost optimization on, a pick left out is `auto`: the model routing picks it. With it off, all three are needed.

How many workers run at once is the task's workers switch, set only by the person: `harness task subagents set --workers 2` (1 is off; with autorun on it means one at a time). The spend limit is the task's Credits limit (`harness task subagents set --credits N`). When Copilot's record of the spend cannot be read, the limit does not stop calls.

The format of `TODO.md` is in [workspace.instructions.md](../../instructions/workspace.instructions.md); the format of `QUESTIONS.md` is in [C](#c-park-do-not-stop).

## When to Use This Skill

**Use it only when the user types `/harness-autorun`.** The board also sends it when the person switches autorun on. You cannot call it yourself, and you cannot suggest "let's just switch autorun on" to save effort.

It fits when the plan is approved, what is left is doing it step by step, and the user will be away and wants to see one diff on return. It does not fit when the requirement or design is not settled, or when the user wants to look at every step.

## Prerequisites

All are needed before switching on. `cannot_turn_on` of `harness task autorun status` lists what is missing.

- The session holds a task at the full tier (it has a `TODO.md`).
- `PLAN.md` is approved by the user and has not changed since.
- `TODO.md` has open steps, written as in [todo-steps.md](../harness-my-task/references/todo-steps.md) (the same for every plan).
- Independent checks may be on or off. Off, the checkpoints are self-checks.

## Step-by-Step Workflows

**First run `harness task autorun status`.** When it says autorun is `on` or `questions`, the board sent you here: go straight to B and do not ask the person anything. In `questions` no step can move: if B finds nothing to do, stop. Otherwise start at A.

**The chat that schedules must use a Claude model.** The worker is a Claude agent and needs the chat's `create` and `edit` file tools; a chat on another model family (Copilot Fusion may pick one) has other file tools, and the worker then cannot write a file. A chat that exists does not read a changed `worker.agent.md` again: open a new chat after any change to it.

### A. Getting ready (before it is on)

1. Run `harness task autorun status` and look at `cannot_turn_on`.
2. **Ask the questions first, with the skill `generic-grill-me`, before you plan.** Ask until no doubt is left: nobody can be asked while it runs, and every open point costs a parked step later.
3. Write `REQ.md`, `PLAN.md` and `TODO.md` as in [prepare.md](references/prepare.md); a plan that is approved already keeps `PLAN.md`, and only its steps are checked.
4. Show the user `TODO.md`. The plan must be approved by the person, and autorun switched on by the person, before you go on.
5. Tell them what they come back to: one list of questions (asked once, answered all at once), then the whole diff to approve. Then stop and wait.

### B. The scheduling loop

You only schedule and keep the record: you write `TODO.md`, `TASK.md`, `LOG.md` and `QUESTIONS.md` and no other file (the worker writes none of the four). Take the first open step (not `[x]`, not `[?]`) and:

1. Call `worker` with the step's whole line copied unchanged from `TODO.md`, then the task path. Pass the model the harness names as the `model` of the call, exactly as written: the push names it for its step, and the autorun line of each prompt names it for the first open step (the routing's pick, the step's own `(model: x)`, or the person's worker default). For a step no text named a model for, leave `model` out: the hook puts in the one that step runs on. Never guess one, and never take the model from `worker.agent.md`. The reviewer always runs on the strong model, whatever the level. When workers is 2 or more (`harness task autorun status` shows the number as `parallel`), see [Parallel workers](#parallel-workers) below.
2. Read the reply. The worker must have run the check the step's SOP names and reported the result. If it did not, call it again for the check.
3. Tick the step in `TODO.md`, update `TASK.md`, and add one line to `LOG.md`: what was done, and a decision with its reason if there was one. Every step gets its line, with no exception. Go to the next step.

**Checkpoints.** A step line with `[check]` has a checkpoint after it; the last step always has one (a plan with no `[check]` has only that one). When every step up to a checkpoint is done, parked or dropped, check it before you start any step after it: a step after an unpassed checkpoint is refused. A stage check judges the done steps only: a parked (`[?]`) step is left out, its missing result is no FAIL, and no worker is called for it (the call is refused). **The last checkpoint is the whole check, and it waits** until every step is `[x]` or `[-]` and no done step still carries `(needs: ...)`: the harness does not open it before, and `review start` for it is refused with the steps named.

- Checks on: `harness task review start --checkpoint N` (N is the step number: the Nth `- [` line of `TODO.md`; ticked, parked and dropped lines count), then call `reviewer`. `n` is the number the person set: it needs `n` passes in a row, each by a new reviewer, and at most `n` + 2 checks. On a FAIL, call the worker for the step the findings are about: its `TODO.md` line copied unchanged (a ticked line is found too), then the findings. Then check again.
- A checkpoint that is not the last is checked on its own steps only: the review package says which steps, and the reviewer puts problems of the whole task or of later steps in a closing `Later:` block (not a FAIL; the last checkpoint is given it). While `TODO.md` has open steps, `task review start` without `--checkpoint` is refused: name the checkpoint.
- Checks off: read the result of the done steps up to N against `REQ.md` and the plan, then `harness task review self --verdict PASS|FAIL --note "<one line: what you checked and found>"`. One pass settles it; at most 3 self-checks. On FAIL, call the worker as above, with what the note says, then check again.
- Each checkpoint has its own count. When it is used up, the harness parks the checkpoint and writes the question `(check N)` itself: you write nothing. Go on, and do not check it again. When the person answers that question, the checkpoint gets more checks and the run checks it again.

**Needs.** When you do a step while a step it depends on is parked (or not checked yet), end its `TODO.md` line with `(needs: <n>)`, or `(needs: 3, 5)`. The board shows it as "not verified, needs step N". The harness never takes the note off. When every step it names is done or dropped, the push tells you: check the step against that result, let the worker fix it if needed, remove the note yourself, and add one line to `LOG.md`. The whole check waits for that. The note at the end of a line does not change which step the line names: copy the line with it or without it.

**What you decide, and write down.** The harness only opens the checks and refuses; what to do after is your judgment. Write each decision as one line in `LOG.md`.

- *A stage check FAILs:* judge each finding. A defect in a done step: the worker fixes it, then check again (above). A finding that only misses the result of a parked step is no defect of this stage, and no worker can fix it: write it as a question for the person in `QUESTIONS.md`.
- *A step is parked:* go on with the others. Before you tick a step that leans on it, decide whether it really does; if so, write `(needs: <n>)`.
- *The person answered:* read each answer. Do the opened steps first; an answer that says a step is not needed drops it. Then judge which done steps the answer changes, let the worker fix them, and settle each `(needs:)` as above.
- *Dropping a step:* only when the person said so (in an answer or in the chat), never by your own choice. Change its line to `- [-] <step> (dropped: <why>)`, `<why>` being what the person said. A dropped step is not done and no worker is called for it. The reviewer of the whole check is told it was dropped and why.


Four hard rules:

- **A failed call is retried once.** A worker call that fails is called again. A reply with `REFUSED:` and no `DONE:` is not a failed call: see the table in Parallel workers. If it fails again, mark the step `[?]`, write the reason into `QUESTIONS.md` with `took: none`, and go on.
- **`QUESTION:` goes into the file.** A reply `QUESTION: <q> | took: <x or none>` is written into `QUESTIONS.md` as the next `Qn`. `took: none`: mark the step `[?]` and go on. Otherwise tick the step and keep the question for the end.
- **A command only the user could approve is refused to the worker, never a stop.** The worker gets no card. A hook writes an `H<n>` line `[held: ...]` in `QUESTIONS.md` with the reason (`took: held`); when the worker's call ends with no `DONE:`, the hook parks the step. If the worker finished the step another way (`DONE:`), check and tick it as usual. If it replies `REFUSED: <command> | <why>` with no `DONE:` and the step already shows `[?]`, write nothing: the step stays parked for the user (a `REFUSED:` for a file another worker holds is the claimed row of the table below, not this). A `[held: ...]` line is not a question to answer: never call it a question or name its `H` number to the user. When only such steps are left, the run ends by itself (`blocked`) and the user goes on with you by hand: tell them, for each such step, the command and why it needs them, and that you run it when they say so, the gate then showing them a card.
- **You never fix a finding.** Reviewer findings go to the worker as its next call. You do not change `DEV/` yourself.

Also:

- Do not ask the user, do not wait, do not promote (`promote --dry-run` only makes the plan and is allowed at the end). Do not change the confirmation line of `REQ.md`.
- **A refused call: do what the refusal says.** Park the step (`[?]`) only when the refusal says so, or when the same refusal comes again with nothing else running (not for busy, overlap, claimed or unbound). Do not go round a refusal. The table in [Parallel workers](#parallel-workers) lists the refusals and what to do. The exception: a refusal that says workers and autorun are off. Stop at once, do not park the remaining steps, and tell the user.
- **When no step can move and questions are open**: do not ask in the chat. Make sure each question is a line in `QUESTIONS.md`, then stop. The run goes to the state `questions`; the person answers all of them at once (on the board, or `harness task autorun answer Q3 "<answer>"`). The harness writes the answers into `QUESTIONS.md`, changes `[?]` back to `[ ]` for each step whose questions are all answered, and wakes you. Do not edit those `[?]` yourself. Read each answer, and do those steps. When the person gives you answers in the chat instead, write them in that same turn: `harness task autorun answer Q3 "<answer>"`, or tick the line `[x]` with ` | answer: <their words>`. A tick counts only in a turn the person's own message started, and only while the run waits for answers or is off; any other tick answers nothing. Never tick a question the person did not answer. A `[?]` that has no open question is not opened by the harness: you change it back to `[ ]` if the step can go on, or write its question into `QUESTIONS.md` if not (the push says so too).
- **When every step is ticked and no question is open** (a question with `took:` other than `none` or `held` is open until answered, and holds the promote: do not run `promote --dry-run` then, just stop and the run goes to `questions`): the last checkpoint is the whole check. When it has passed, run `harness task promote --dry-run`, and stop. When `DEV/` holds only `DEV/_server/`, there is no promote: run the scripts on DEV where a tool pack's skill says so and record what they printed (`RUNS/DEV/`); where only the user may run them, `harness task handoff run` parks that step with a question; then go on.

### Parallel workers

Only when the task's workers switch is 2 or more (the person sets it: `harness task subagents set --workers 2`; you cannot). With 1, call one worker at a time as above.

- One step goes to one worker. Start the call message with the step's whole line copied unchanged from `TODO.md` (`(files: ...)` included): the engine finds the step by that text and holds its files. A paraphrase finds no step.
- A step that changes files ends with `(files: path, path)`. Two steps that list the same file never run at the same time: the call for the second is refused (overlap).
- Take up to N open steps whose files do not overlap and that do not need each other's result, and call a worker for each **in the same reply**. Only then do they run together. N is the workers number.
- A step with no `(files: ...)` that changes files: call one worker for it while no other worker runs, and wait for its reply. Never do it yourself.
- Read the `DONE:`, `REFUSED:` and `QUESTION:` lines of each reply and nothing else. Tick each step, update `TASK.md` and add the `LOG.md` line when its own worker replies, as in B.
- The call is refused, the step is not. A refused call does not park the step. You cannot wait: read the replies you have or do other work, then call again; with nothing else to do, end the turn (in autorun the run goes on by itself). Do not call again at once.

| Refusal says | What to do |
| --- | --- |
| busy (N calls are running) | Read the replies you have or do other work, then call again for this step |
| overlap (another step holds a file this step lists) | Call another step whose files are free; call this one again after that worker replies |
| claimed, or a reply has `REFUSED:` for a file a running worker holds | Not a failed call. Do not go round it and do not re-split the step. After that worker ends, call a worker for this step again |
| unbound (a write refused: the step of the session is not known) | Not a failed call. Call the step again after the other workers end; do not park it for this |
| stalled (nothing moved in the last calls) | Do not park the step and do not write its question. End the turn: after a few rounds with nothing moved the harness parks the step and writes the question itself |
| checkpoint (a step after a checkpoint that has not passed) | Check that checkpoint first (as in Checkpoints), then call again |
| write (a file other than `TODO.md`, `TASK.md`, `LOG.md`, `QUESTIONS.md`) | Do not write it: call the worker for the step |
| ask (you asked the user while open steps remain) | Write the question as a line in `QUESTIONS.md`, park the step only if it needs the answer, and go on |
| plan (a write to `PLAN.md`) | Write the change as a question in `QUESTIONS.md` and mark each step it touches `[?]` |
| pit (end this turn) | End the turn; the run goes on after a short stop |
| model (not allowed) | Call again with the model the refusal names, as the `model` of the call |
| reviewer model (the work was done on a stronger one) | Call the reviewer again with the model the refusal names, or a stronger one |
| a command only the user could approve (`REFUSED: <command> \| <why>` from the worker) | In autorun: the hook parked the step (`[?]`); write nothing, go on. Autorun off: run that same command yourself, once: the card is then yours and the user approves it. Never call a worker again for it |
| off, ended | Stop; do not park the other steps; tell the user |
| Credits limit reached | Stop calling; do not park the open steps; tell the user in one line; the run ends with `budget` |

### C. Park, do not stop

You park a step; you do not stop the run. To park: mark the step `[?]` and write one line in `QUESTIONS.md`. If the file does not exist, create it first with the heading `# Open questions` and a blank line:

```text
- [ ] Q3 (step 5) Which calendar marks a late order: business days or all days? | options: Business days / All days | why: the cut-off date of step 5 depends on it | took: none
```

`options:` (the choices, split by ` / `) and `why:` (what depends on the answer) are optional, in either order, before `took:`. Give options when there are a few clear ones. `Qn` counts from 1 and is never reused; `(step N)` is the `TODO.md` step (`(check N)` is a checkpoint whose checks are used up: the harness writes it, and when it is answered the checkpoint is checked again). `took: none` means the step is `[?]`; any other `took` means the step is done and the person confirms it at the end. An answered line is `[x]` with ` | answer: <answer>` added; an answer of several lines goes on in the lines right after it, each starting with `  > `: read them as part of the answer. The code parks too, with its own question: a step with no progress after several calls, a checkpoint whose checks are used up, a handoff to run outside the harness.

In autorun you cannot write `PLAN.md`: the write is refused. Write the change you want as a question, and mark each step it touches `[?]`.

The code, not you, stops the run, and only for these:

| Reason | The fact |
| --- | --- |
| `done` | No open step, questions answered, the last checkpoint passed, write-back plan made |
| `budget` | The task's Credits limit is reached |
| `integrity` | The integrity guard fired, a guardrail file is not what the user accepted, or `PLAN.md` is no longer the approved version |
| `person` | The user switched it off or pressed stop |
| `agent` | You ran `autorun off` because going on would do harm |
| `error` | The board's relay failed three times in a row |
| `blocked` | No step can move, no question waits, and the steps left wait for a command only the user could approve |

There is no time limit and no step limit. Run `harness task autorun off --reason "<why>"` **only when going on would do harm**: see [when-to-park.md](references/when-to-park.md). The board shows the reason.

## Gotchas

- **Do not tick a step the worker did not finish.** The reviewer and the user check it.
- **Do not settle a trade-off the plan does not cover.** The worker takes a safe way and reports it in `took`, or you park the step. The user decides at the end.
- **Do not call a subagent other than `worker`, `reviewer` and `mapper`.**
- **A new session carries on the same run.** Read `TASK.md`, `TODO.md` and `QUESTIONS.md`.

## Troubleshooting

| Issue | Solution |
| --- | --- |
| `task autorun on` says it cannot be switched on | Supply what it lists |
| The run stopped | `harness task autorun status`, read `stopped`, tell the user |
| The run is in `questions` | The person answers all questions (board, or `harness task autorun answer`); it then goes on by itself |
| The user is back and wants it to go on after a stop | They switch it on again (Subagents window, or `harness task autorun on` with the three picks) |
| The user wants to see progress | `harness task list --watch` or `harness task autorun status` |
