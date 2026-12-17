# Getting ready before switching autorun on

Nobody can be asked while autorun runs. Ask everything here, with `generic-grill-me`, before you plan.

## Check item by item

| What is needed | How to check | When it is missing |
| --- | --- | --- |
| A task, at the full tier | `harness task status` | No task: use the skill `harness-my-task`. Not full: `harness task upgrade --tier full` |
| A clear requirement | Read `REQ.md`, look at "Done when" | Complete it with the user. If the standard cannot be put in words, autorun does not fit |
| An approved plan | `harness task status` | Write `PLAN.md`; the person approves it |
| Steps in `TODO.md` | Read it | Write or fix them as below |
| The files to change are fetched | They are under `DEV/` | `harness task fetch <repository>/<path>` |

## The steps in `TODO.md`

They are written as in [todo-steps.md](../../harness-my-task/references/todo-steps.md), the same for every plan. A plan written before autorun was thought of may fall short: read `TODO.md` against that page, and fix the steps that do not hold (no `(PLAN §x)`, too broad, a "check with the user" step, no `[check]` in a long list). `TODO.md` is not part of the approval, so this needs no new approval; a change to `PLAN.md` does.

## What to ask the user before switching on

- Is anything in the plan "to be decided later"? Decide it now.
- Is there a step they want to do themselves? Take it out of `TODO.md`.
- How long will they be away, and how many workers at once, and what Credits limit? The run has no time or step limit: the Credits limit is the only brake. More workers only help when steps touch different files: steps with the same file wait for each other. The limit is the task's (`harness task subagents set --credits N`); the workers number is `harness task subagents set --workers 2`.
- Independent checks on or off? Off, each checkpoint is a self-check by the agent. The person sets it on the task page.
- The three picks: main model, worker model, compact percent. With Harness cost optimization on they may be left to `auto`.
