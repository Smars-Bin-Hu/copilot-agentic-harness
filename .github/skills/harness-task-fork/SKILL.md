---
name: harness-task-fork
description: 'Start the next task from a task that is done: RCA to development or fix, development to test (all environments in one test task), test with defects to fix, design to development. The old task''s conclusions and materials are copied into the new task; its state, checks and code are not. Use when the user says "fork this task", "fork it to a new task", "start a task based on task X", "the RCA is done, now develop it", "now test what we built". Keywords: fork, fork task, next task, based on task, from task, continue as new task, carry over.'
type: workflow
specificTo: generic
---

# Fork a task

`harness task fork` makes the new task as `task new` does (this session picks it up, so it runs only in a chat with no open task; from an open task's chat you propose the fork) and copies the old task's context into the new task's `REF/from-<old>/`. The old task is not changed: it keeps its report, its checks and its history, and stays open or closed as it was.

## When to Use This Skill

- The user wants the next piece of work to start from a task that is done, and keep what it found.
- Not for going on with the same task (that is `harness-my-task`: `task open`), and not for raising its tier (`task upgrade`).
- Not for a new task you think of yourself while working: propose it (`harness-who-does-it`, `task propose ... --from`), and the person starts it from the card.

**Who starts it: auto**, when the user asks for it.

## Step-by-Step Workflows

1. Find the old task and the new kind. Run `harness task list --all` when the user did not name the old task. If the new kind is not clear, ask once with numbered options (`dev`, `fix`, `test`, `design`, `rca`, `kb`, `other`).
2. **In a chat that already works on an open task** (the usual case: the user asks in the old task's chat), propose the new task instead of forking here: `harness task propose <new name> --from <this task> --kind <kind> --text "<what to do>" --session-id <id>` (`--from` names only this chat's task; to fork from another task, leave `--from` out and write "fork from <old task>" in `--text`: the new chat forks). The person starts it with one click on the card, in a chat of its own; the gate refuses `task fork` in this chat, because the chat would move to the new task and leave the old one without its chat. Stop here: the new task's chat goes on from step 3.
   **In a chat with no open task** (a chat the board made for the fork, or a new chat): run `harness task fork <new name> --from <old task> --kind <kind> --session-id <id>` (the session id is at the top of the prompt rules; `--tier` only when the user asked for one).
3. Read `REF/from-<old>/FORK.md` first, then the files that matter for this pair of kinds:

   | From → to | Read first |
   | --- | --- |
   | dev → test | `REQ.md` (one case per "Done when" item is the size of the test), `PLAN.md` (how to accept; its line `Self-test on DEV:`), `CHANGES.diff`, `RUNS/` (what DEV already showed: DEV is not in the test guide unless the user asks to test it again), `TEST.md` (its `IST` checks are for this task), the branch in `FORK.md` (what is tested) |
   | test → fix | `TEST/defects.md` (the open defects are what to fix), the results of each environment |
   | rca → fix | `RCA.md` (the root cause names the defect) |
   | test → dev | `TEST/` (defects that are really new work: the new requirement comes from them), the results of each environment |
   | rca → dev, design → dev | `RCA.md` or the design, `REQ/` (the user's documents) |

4. Write the new task's `REQ.md` from those files and from what the user asked now. Do not fill in the confirmation line: only the user does, and a `rca`, `design` or `qa` needs no confirmation. A `fix` has no `REQ.md`: name the defect at the top of `PLAN.md`. A `test` has none either: its `TEST-GUIDE.md` says what is tested, and nothing is confirmed.
5. Go on as `harness-my-task` says for the new kind (plan, test guide, and so on). The old task stays as it is: do not ask whether to close it (the user decides on the board, [how a task ends](../harness-my-task/SKILL.md)).

## Gotchas

- **After a development task's promote, its test task is a card, at once.** The promote's output gives the whole `task propose ... --from` command: run it, ask nothing, and read no files for it (the new chat reads `REF/from-<old>/`). The development task stays open for the user's Accept. One card per task: once it proposed a test task (open, started or dismissed), a later promote gives no command; a test task the user asks for in words is proposed as usual.
- **One test task covers every environment.** For development to test, fork once: the test task goes through the environments of its `TEST-GUIDE.md` step by step. Do not fork once per environment.
- **What is in `REF/from-<old>/` is reference, not this task's result.** Do not edit those files and do not copy them to the root of the task: the root is the new task's own work, and the checks look at it.
- **The old task's state does not come along**: approvals, checks, TODO and `DEV/` stay with it. The new task needs its own requirement confirmed (a `fix` and a `test` have none), its own plan approved (a `test` has no plan), its own checks. The code the old task wrote is on the branch named in `FORK.md`, not in `DEV/`.
- **What was done is in `CHANGES.diff`, not in the old `REQ.md`.** The old requirement says what was asked; when the two disagree, write the new requirement from the diff and `LOG.md`, and tell the user about the difference.
- **Do not fork into a name that exists**: the command refuses and copies nothing. Pick another name, or `task open` the existing task.

## Troubleshooting

| Issue | Solution |
|-------|----------|
| `There is no task ... to fork from` | Use the name as `harness task list --all` shows it |
| A file is listed in `FORK.md` as too large | Read it in the old task's folder; the old task is still there |
