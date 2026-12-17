# Getting ready before switching autorun on

Nobody can be asked while autorun runs. Ask everything here, with `generic-grill-me`, before you plan.

## Check item by item

| What is needed | How to check | When it is missing |
| --- | --- | --- |
| A task, at the full tier | `harness task status` | No task: use the skill `harness-my-task`. Not full: `harness task upgrade --tier full` |
| A clear requirement | Read `REQ.md`, look at "Done when" | Complete it with the user. If the standard cannot be put in words, autorun does not fit |
| An approved plan | `harness task status` | Write `PLAN.md`; the person approves it |
| Steps in `TODO.md` | Read it | Break the work down as below |
| The files to change are fetched | They are under `DEV/` | `harness task fetch <repository>/<path>` |

## How to write the steps in `TODO.md`

The worker starts every step with an empty head. A step must carry what it needs.

- One step, one line, one task: `- [ ] <what to do> (PLAN §<section>)`.
- Name the `PLAN.md` section the step follows. The worker reads that section, not the whole plan.
- Name the file to change and what comes out, so a step can be told done or not.
- If the step's SOP names a check, say so. The worker runs it before it hands back.
- When the step changes files, end it with `(files: path, path)` (last on the line), the paths relative to the task folder (`DEV/...`). A step that only reads has none. A step with no `(files: ...)` still gets the level's worker model. Workers are handed steps by these files, and two steps with the same file never run at the same time.
- Order at the end of the line: `(PLAN §x)`, then `(model: <id>)`, then `(files: ...)`, then `[check]` where the step has a checkpoint. For a hard step, add `(model: <id>)` of a stronger model; a model below Sonnet is not taken (workers run on Sonnet at medium thinking at least). `<id>` has no space and no bracket. Leave it out for the rest: they use the default model. (`(needs: N)` is written later, by the agent in the run, and goes last.)
- Order by what depends on what.
- Put `[check]` on the steps after which the work should be checked, by the size of the work: after a risky step, or after a group of steps that make one result. About one per 3 to 5 steps. The last step always has a checkpoint, so leave it out there. A checkpoint is a barrier: no step after it starts before it has passed. Each checkpoint is checked by the independent reviewer when checks are on, and by a self-check when they are off.
- The self-test on DEV is a step (or a few) at the end of `TODO.md`, after the development steps (timing: [harness-my-task](../../harness-my-task/SKILL.md)). Its worker runs the checks, records the runs and writes their sections in `TEST.md`: list `TEST.md` in its `(files: ...)` so two workers never write it together. A failed check is fixed and run again before the step is ticked. What only the person can run becomes a question in `QUESTIONS.md`.
- Do not write the check or the promote as steps. The loop does the checks at the checkpoints and the promote after the last one.
- No step like "check with the user": nobody is there. A point that needs a person goes into `QUESTIONS.md` during the run, or is asked now.
- About 5 to 15 steps.

Good:

```text
- [ ] Add the column delay_minutes in DEV/sim_repo/sql/orders_delay.sql (PLAN §2) (files: DEV/sim_repo/sql/orders_delay.sql)
- [ ] Rewrite the date join in DEV/sim_repo/sql/load_orders.sql, run the row-count check in the SOP (PLAN §3.2) (model: claude-opus-5.5) (files: DEV/sim_repo/sql/load_orders.sql) [check]
```

Bad:

```text
- [ ] Develop
- [ ] Check the definition with the user
```

## What to ask the user before switching on

- Is anything in the plan "to be decided later"? Decide it now.
- Is the DEV connection open for the task? If not, the writes of the self-test are held and become questions.
- Is there a step they want to do themselves? Take it out of `TODO.md`.
- How long will they be away, and how many workers at once, and what Credits limit? The run has no time or step limit: the Credits limit is the only brake. More workers only help when steps touch different files: steps with the same file wait for each other. The limit is the task's (`harness task subagents set --credits N`); the workers number is `harness task subagents set --workers 2`.
- Independent checks on or off? Off, each checkpoint is a self-check by the agent. The person sets it on the task page.
- The three picks: main model, worker model, compact percent. With Harness cost optimization on they may be left to `auto`.
