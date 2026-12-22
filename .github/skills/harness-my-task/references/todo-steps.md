# Writing the steps of `TODO.md`

Write the steps this way every time you write `PLAN.md`, whoever you think will do them. After the plan is approved, the person may switch on workers or autorun at any time, and a run takes `TODO.md` as it is: nothing rewrites it at the switch. A step written this way works for you too.

A worker starts every step with an empty head, and while autorun runs nobody can be asked. So a step must carry what it needs.

## One step

- One step, one line, one task: `- [ ] <what to do> (PLAN §<section>)`.
- Name the `PLAN.md` section the step follows. The worker reads that section, not the whole plan.
- Name the file to change and what comes out, so a step can be told done or not.
- If the step's SOP names a check, say so. The worker runs it before it hands back.
- When the step changes files, end it with `(files: path, path)`, the paths relative to the task folder (`DEV/...`). A step that only reads has none; it still gets the level's worker model. Workers are handed steps by these files, and two steps with the same file never run at the same time.
- For a hard step, add `(model: <id>)` of a stronger model; a model below Sonnet is not taken (workers run on Sonnet at medium thinking at least). `<id>` has no space and no bracket. Leave it out for the rest: they use the default model.
- Order at the end of the line: `(PLAN §x)`, then `(model: <id>)`, then `(files: ...)`, then `[check]` where the step has a checkpoint. `(needs: N)` is written later, by the agent in a run. The mark `<- now` of the step in progress goes after all of them.

## The list

- Order by what depends on what.
- Put `[check]` on the steps after which the work should be checked, by the size of the work: after a risky step, or after a group of steps that make one result. About one per 3 to 5 steps. The last step always has a checkpoint, so leave it out there. A checkpoint is a barrier: no step after it starts before it has passed. This holds in a run of autorun: the independent reviewer checks it when checks are on, a self-check when they are off. Without a run nothing stops at a `[check]`: the finished work is checked once, as a whole.
- When the company has code standards (`harness doctor` says how many rules) and the plan changes code of a target repository, the last step that changes files is the skill `generic-code-standards`, before the self-test on DEV: `- [ ] Check every code standard with the skill generic-code-standards (PLAN §x) (files: STANDARDS-CHECK.md)`. Without it the promote dry run stops, and a run has to add it after its last check.
- The self-test on DEV is a step (or a few) at the end of `TODO.md`, after the development steps (timing: [harness-my-task](../SKILL.md)). Its worker runs the checks, records the runs and writes their sections in `TEST.md`: list `TEST.md` in its `(files: ...)` so two workers never write it together. A failed check is fixed and run again before the step is ticked. What only the person can run becomes a question in `QUESTIONS.md`.
- Do not write the check or the promote as steps. The checks come at the checkpoints and the promote after the last one.
- No step like "check with the user". A point that needs the person is asked before the plan is approved, or goes into `QUESTIONS.md` during a run.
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
