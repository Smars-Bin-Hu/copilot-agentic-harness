---
description: 'Rules for reading and writing files in .workspace/'
applyTo: '.workspace/**'
---

# Rules for .workspace

The layout of `.workspace/`, and what the gate can and cannot guard, are in [.workspace/README.md](../../.workspace/README.md).

## The task folder

Every file has one of these places. Make no other top-level folder; a skill that writes files uses these places too.

```text
<task>/
  TASK.md REQ.md PLAN.md TODO.md LOG.md QUESTIONS.md   the task's documents
  RCA.md, DESIGN.md, notes, read-only queries           work that stays in the task; no approval
  TEST.md                         dev and fix: one `##` section per check you ran on DEV (Expected, Runs `[E2] FAIL, [E4] PASS`, Result PASS|FAIL|SKIPPED|IST, Got, Why, Fix); runs only as `[E<n>]`, never a copied output; the Test page reads it
  trial-<name>.<ext>              a change tried on DEV before the plan (each write approved), never written back
  REQ/ REF/ INBOX/                what the user gave; read only
  DEV/<repository>/<path>         the change to write back (promote); after the plan is approved
  DEV/_server/<path>              a script run on a server, never written back; after the plan is approved
  TEST/                           read-only checks that show the result (a query to run again in a higher environment)
  TEST/scripts/                   in a test task: the scripts it runs in an environment, writes too; no plan
  RUNS/<ENV>/                     what every run printed, whole (`task run record`): the evidence
  READ/  OUT/<system>/            code copied only to read (`task fetch --read`, seldom needed); what was sent to an outside system
  SKILLS/<name>/                  skills being built (`generic-workflow-build`), never installed from here
  .task/ REVIEW/ SNAPSHOT/ OUTBOX/ CHANGES.diff PROMOTE-PLAN.diff   the CLI and the hooks only
```

## Rules

- A task folder is `sandbox/tasks/<task>/`. `harness task new` makes it. Do not make one yourself.
- A session with a task writes only inside that task folder:
  - Read `TASK.md` first, then what it points to; update it before you stop.
  - The requirement is in `REQ.md`; when it changes, change that file first. `REQ/`, `REF/` and `INBOX/` hold what the user gave (documents; results they put in on the task page) and are read only. In `REQ/`, read `INTAKE.md` first and the converted `.md` and `.csv` files; the originals (`.docx`, `.xlsx`) are in `REQ/originals/` and are not read.
  - Number each item of "Done when" by who can show it, as the template does: `[T…]` the task files, `[R…] <ENV>:` a run in that environment before the write-back (you or the user: the next two points), `[A…]` after the write-back. A check judges only `[T…]`, and `[R…]` by its saved result.
  - A fact from an environment (a count, a sample, a job's state) is a saved run with a number: run it yourself when the system is listed (`generic-evidence-run`: the exact command, with no check of the way in before it, the output whole into `RUNS/<ENV>/`, `harness task run record --run-by agent`), and cite the number as `[E<n>]` where the fact is used. A write or a procedure runs only as the gate decides (held for the user by default).
  - What only the user can run (the system is not listed, or the gate handed it to them): `harness task handoff run --env <ENV> --what "<what to run>"`, tell the user, stop. When they bring the output (in the chat, or in the newest folder of `INBOX/<ENV>/`, which holds `given.txt`, `ran.txt` and `image-N`; a command run with the board's Run button is in `INBOX/BOARD/<time>/`; a picture pasted in the chat is a file whose path the chat lists): record it with `harness task run record --env <ENV> --given-file <file> --ran-file <file> --evidence "<picture path>::<what it shows>"` (it writes `RUNS/<ENV>/results.md`, copies the pictures and clears the handoff), and check it against every R item before you call the work finished (what is missing, ask for again). No check can start before; when the harness finds a run missing as it opens a check, it marks the handoff itself.
  - `TODO.md`: one step per line, `- [ ] <text>`, `- [x]` done, `- [?]` parked (it waits for an answer; in autorun the harness changes it back to `- [ ]` when all its questions are answered; a `[?]` with no open question is changed back by the agent), `- [-] <text> (dropped: <why>)` dropped (only after the person said it is not needed). A step's number is its place among the `- [` lines of the file; ticked, parked and dropped lines count. A step may end with `(model: <id>)`: the model the worker uses for it. `<id>` has no space and no bracket. A step with `[check]` has a checkpoint after it (the last step always has one); `(needs: N)` at the very end marks a step done while step N was parked or not checked. How to write the steps, for any plan: [todo-steps.md](../skills/harness-my-task/references/todo-steps.md); how a run uses them: [harness-autorun](../skills/harness-autorun/SKILL.md).
  - `QUESTIONS.md` holds what a person must answer during an autorun run, or at a checkpoint whose checks are used up. Before you read, write or tick a line in it, read "Park, do not stop" in the skill [harness-autorun](../skills/harness-autorun/SKILL.md): it holds the format, and who writes what while autorun is on.
  - Work that stays in the task (RCA, design, notes, a read-only query or script run only to look at something) goes at the root of the task folder and needs no approval. A read-only check that shows the result, to run again later or in a higher environment, goes in `TEST/`; it needs no approval either.
  - Code that leaves the task goes in `DEV/`. The plan is in `PLAN.md`; `DEV/` can be written only after the user approves it. From then on, change and delete files in `DEV/` yourself, without asking the user. Any other write to the outside (a system, a place outside the task) is the gate's to judge: when it holds one, the user can approve it.
  - A test task has no `PLAN.md` and no `DEV/`: what it runs in an environment goes in `TEST/scripts/`, and the gate judges each run. The rules: [generic-test-guide](../skills/generic-test-guide/SKILL.md).
    - To write back to a target repository: `DEV/<repository>/<path>`.
    - A script run on a server (in a database; DEV is the agent's workbench): `DEV/_server/<path>`. It is never written back: the change itself goes to the repository, and higher environments get it from there (promote, then the team's pipeline) or from the user. An old task may still have it as `DEV/_manual/`: the same. The agent deploys it on DEV only, where a tool pack's skill says so (`sqlserver-jobs`), as the gate decides; what it printed goes whole into `RUNS/DEV/` with `harness task run record --run-by agent`. Where only the user may run it: `task handoff run`. A dry run and a commit run are two files here (`<name>.sql`, `<name>_commit.sql`), not a folder of their own. To change a file that is in no target repository, ask the user to put its current version in `REF/`, then run `task fetch _server/<path> --from <task>/REF/<file>`, so the Changes tab shows what you changed.
  - Environments: the agent deploys a change (creates or alters objects, changes configuration) on DEV only; higher environments get it from the repository. It runs a job or a read-only check on DEV by default, and on IST only when the user said so for this task (the gate still decides each call). QAT and PROD are the user's. A test task may put a missing piece into an environment by hand when the user tells it to: a stopgap, still a defect ([generic-test-guide](../skills/generic-test-guide/SKILL.md)).
  - Before the plan is approved, you may try the change on DEV (each write as the gate decides, approved by the user), to prove it before you plan. That is a trial, not the work: the plan still covers what leaves the task. The script of a trial is `trial-<name>.<ext>` at the task root; when it is also the result, it goes into `DEV/_server/` after the plan. Record each run as evidence, and give `PLAN.md` a section `Done before the plan` that lists the writes with their `[E<n>]` and says how to undo each one if the plan is turned down. The ribbon on the board marks the plan step while such writes exist.
  - "DEV" in what the user says may be an environment, not the task's `DEV/` folder. When you cannot tell, ask.
- Files in a target repository cannot be changed directly. Fetch them into `DEV/` with `task fetch`, change them, then run `task promote`: `--dry-run` first, then the user approves. A promote commits the work on a feature branch and pushes it unless the user unticked Push (never to a protected branch, never forced); the task then waits for the user's Accept.
- Fetch several files in one call: `harness task fetch <repo>/<a> <repo>/<b>`, or a folder. Not in a loop or a variable (the gate refuses a harness command it cannot read), and not as calls side by side (they wait for the same task lock).
- **Fetch only what you will change.** What you only read, in a target repository or the knowledge base, you read where it is: open it, list it, search it in its folder (`harness target list` gives the folder, the branch it is on and whether it is clean). No copy, no plan. What counts is the base branch: when the repository is on another branch, or that file has changes not committed, read `git -C <folder> show <base branch>:<path>`. Do not switch its branch: the user may be working there.
- Do not write these directly: `.task/`, `REVIEW/`, `SNAPSHOT/`, `OUTBOX/`, `READ/`, `CHANGES.diff` and `PROMOTE-PLAN.diff` in a task folder, and `reports/` and `super/`. The CLI writes them, and a hook refuses.
- A task folder is ignored by git, so search tools do not find the files in it. Read them by path, or use `ls` in the terminal.
- Run a task's `.ps1` with `powershell -ExecutionPolicy Bypass -File <file>`. Never change the script policy of the computer: a lasting `Set-ExecutionPolicy` waits for the user.
- A parent folder must exist before you create a file in it. Make it in the terminal: `mkdir -p` on macOS/Linux, `mkdir` on Windows.
- Do not paste a whole file (`PLAN.md`, `PROMOTE-PLAN.diff`) into the conversation. When you point at a file, write the link with the path from the repository root, `[PLAN.md](.workspace/sandbox/tasks/<task>/PLAN.md)`: a path from the task folder does not open. Do not tell the user where to press to approve, and do not give the task page address unless the user asks.
- `goals/<id>/` holds the records of the retired `/generic-goal-driven` (before 1.9.7). Do not start new ones: a long job is one task with a plan run by autorun.
