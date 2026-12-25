---
name: harness-my-task
description: 'Open a task, go on with a task, switch tasks, raise the tier of a task. Use it first when the user wants files produced or changed (RCA, design, development plan, development, fix, tests, knowledge base update); also when the user says "go on with task X", "switch to task X" or "this task has to change the repository now". Ask with numbered options until things are clear, then run harness task new, task open or task upgrade. To fork a task, use harness-task-fork. Keywords: my task, new task, open task, go on, continue task, switch task, upgrade task, task folder, TASK.md, task new, task open.'
type: workflow
specificTo: generic
---

# My task

One task, one folder. The folder is `.workspace/sandbox/tasks/<task name>/`, and the `TASK.md` in it lets any new session go on with the work. This skill only asks until things are clear and runs the commands; the CLI makes the folder and the files.

## When to Use This Skill

- The user wants you to produce or change files, and this session has no task yet.
- The user wants to go on with an existing task, or to switch from one task to another. Pick the task up even when the user only asks "how far is that task": without that, this session is not under the task rules, and independent checks cannot be used.
- A task grew halfway: it was only Q&A or an RCA, and now it has to change a target repository.

Do not use it for a plain question answered from what you know, which touches no file and no server.

**A small chore on a ticket is a Q&A task too** (link it, read it, add a comment, change a field): one or two steps, no `REQ.md`, no `PLAN.md`. Run `harness task new <name> --kind qa --session-id <session id>` and do it with the tool pack's skill. A write to the outside system still goes through the gate: it is held for the user to approve (the card shows the exact words: that is their yes), or goes through for an item the task is linked to and the user opened for the agent (the button on the card, or `harness task allow --links`). When the chore is done, deliver the task ([how a task ends](#5-end-the-task)); if a write is still held, say so in the summary. A change that needs thought or several steps is not a chore: ask the user for the kind as usual.

**A look is a Q&A task, with no questions asked.** When the user asks to look at something on a server or in files ("run this query on DEV", "what does IST return"), skip step 2: run `harness task new <name> --kind qa --session-id <session id>` at once, do the look (skill `generic-evidence-run`), write the answer into `TASK.md`, then deliver the task ([how a task ends](#5-end-the-task)). Asking which task or kind, a requirement to confirm and a log are for work, not for a look. It is a new task even when an open task has a like name, or a file attached to the chat is from one: pick an open task up only when the user names it.

**A task made from the board is opened first.** Its first message gives the name and the kind: run `harness task new` (or `harness task fork`) at once, before you read, look anything up or ask. Questions about the work, `generic-grill-me` included, come after, inside the task.

## Prerequisites

- The session id: the rules at the top of every prompt have a line "Current session id". Use it as written for `--session-id`. Only `task new`, `task fork`, `task propose`, `task open` and `task review after` take it; `task deliver`, `task set-domain` and every other command refuse it.
- Every command is `harness <command>`.

## Step-by-Step Workflows

### 1. See which tasks there are

Run `harness task list`. It costs the user no time, and the output has each task's name, kind, tier and what it waits for.

### 2. Ask the user, all at once

Do not ask again what the user has already made clear. If you have a question tool (one that offers single choices), use it; if not, list numbers in the chat and let the user answer with a number. Stop after asking and wait for the answer.

1. **New, or go on with one?** List the tasks from step 1 that are not closed, plus one item "new". Skip this question when there are no tasks.
2. **Kind** (only for a new task):

   | No. | Kind | `--kind` | Done when | Default tier |
   | --- | --- | --- | --- | --- |
   | 1 | Q&A: a look at a server or files, the knowledge base included | `qa` | The answer has a source; a look on a server names each command and what it returned. Delivered when answered | light |
   | 2 | RCA | `rca` | There is a chain of evidence: what was seen, logs, root cause, verification | medium |
   | 3 | Design, development plan | `design` | There are options and trade-offs | medium |
   | 4 | Development | `dev` | The changes match the approved plan; what its line `Self-test on DEV:` names is recorded in `RUNS/DEV/`, or the line says why it is skipped | full |
   | 5 | Fix: a small defect of something that exists (from an RCA, a test or the user's words) | `fix` | The defect the plan names is fixed and a record shows it; the change stays inside that defect. No `REQ.md`: the finding or the user's sentence is the requirement | full |
   | 6 | Testing | `test` | Cases and results are on disk | full |
   | 7 | Knowledge base update | `kb` | The source is clear; it goes through promote | full |
   | 8 | Other: a broad question or a look at a situation whose findings are kept, none of the above | `other` | No fixed standard: write the one you propose into "Done when" in `REQ.md`; the user confirms it on the board before you start the work | medium |

   **Do not force a fit.** The first seven are only the common ones. When what the user wants is broad ("have a look at this situation", "is this approach worth doing"), or spans several kinds, or is hard to tell, pick 8. With the wrong kind, the standard for done is wrong. When you notice a wrong kind later, tell the user: only a Q&A task changes its kind (`task upgrade --kind`); any other is forked.

3. **Does a target repository have to change, or will a script from the task run on a server (in a database, DEV too)?** (Ask for kinds 1, 2, 3, 8.) If so, use the full tier: add `--tier full`.

Do not ask for the task name: make up a short English one (lower case, hyphens) and tell the user what it is after opening. It is the folder name, and it is typed in every command, so the rule is strict (1.9.2): lowercase `a-z`, digits and single `-` only, starting with a letter, 3 to 48 characters, no `--` and no `-` at the end, and not a name Windows keeps for a device (`con`, `nul`, `com1`...). The command refuses anything else and says the name to use. The branch name defaults to it.

### 3. Run the command

| Case | Command |
| --- | --- |
| New | `harness task new <task name> --kind <kind> [--tier light\|medium\|full] --session-id <session id>` |
| New, while this chat works on another open task | `harness task propose <task name> --kind <kind> --text "<what to do>" --session-id <session id>`: the user starts it with one click (`task new` is refused there) |
| Go on, or switch over | `harness task open <task name> --session-id <session id>` |
| It grew | `harness task upgrade --tier <tier>` |
| A Q&A turned into other work | `harness task upgrade --kind <kind>`: the kind changes, and the tier rises to that kind's own if it is lower |
| Checks of a closed task the user asked for | `harness task review after <task> --session-id <session id>`, then `harness task review start --task <task>` and the reviewer. Do not `task open` it: that starts a new round and moves `DEV/` aside. The task stays closed; a fix is a new task (`task fork`) |

What each tier has (a tier only goes up: when unsure, pick the lower one and run `task upgrade` later):

- `light`: only `TASK.md`.
- `medium`: adds `REQ.md`, `REQ/`, `REF/`, `LOG.md`.
- `full`: adds `TODO.md`, `DEV/`, `TEST/`. A `fix` and a `test` have no `REQ.md`.

`task new` makes these files from templates. They exist already: change them with an edit, never with a create.

### 4. Do what the output says

- First read the `TASK.md` that `read_first` in the output points to, then what it points to.
- Do what `next` in the output says.
- For a new task: fill in "Doing now" and "Next step" in `TASK.md`. When there is a `REQ.md`, write the requirement as you understand it: what the user meant, with nothing of your own added; what is not clear goes under "Not clear yet" and is asked. A `dev` or `kb` task of the full tier and a task of kind `other` then wait for the user to confirm it on the board. A `fix` has no `REQ.md`: name the defect at the top of `PLAN.md`; the plan approval is the user's look. A `test` has no `REQ.md` and waits for nothing: [generic-test-guide](../generic-test-guide/SKILL.md). For `qa`, `rca` and `design`, on any tier, tell the user where it is and go on: do not ask for a confirmation and do not wait for one.
- When `REQ/` holds an `INTAKE.md` (business documents, converted by `harness task intake convert`), write `REQ.md` with the skill `generic-req-review`.
- A ticket or work item the user names for the task (`ado:12345`, `jira:ABC-1`): `harness task link add <type>:<id> --task <name>`, only for an id the user gave. A write to it that the user asked for goes straight to the tool pack's command, with no question first: the held card shows the exact words, and that is their yes. Do not update it unasked: the output of `task deliver` or of the promote says when to ask. When the user says yes after the task is closed, `task open` it first: a held write shows as a card only while the task is open.
- Write the steps of `TODO.md` with `PLAN.md`, as in [todo-steps.md](references/todo-steps.md), every time: the person may switch on workers or autorun after the approval, and the run takes the steps as they are. In short: one step a line with its `(PLAN §x)`, `(files: ...)` on a step that changes files, `[check]` about every 3 to 5 steps, no "check with the user" step.
- For a task of kind `other`: there is no ready standard for done, so the user confirms it. Write `REQ.md` with "Done when" (ask "what would make you say this is good enough?"; if the user cannot say, write your suggestion), end your turn and tell the user the requirement waits for their confirmation on the board. Start the work only after they confirmed it; `task deliver` is refused before.
- When the output has `kind_skills` (a `kb` task has): those skills do the work of this kind of task, and Copilot does not list them. Before a step, pick the one that fits, read its `SKILL.md` at the path given and follow it; `harness skill list` says when each is used.
- For a task of kind `kb`: the knowledge base cannot be changed directly. First run `harness target list` and find the repository whose `knowledge_base` is `true` (for example `kb`). If there is one: fetch files with `harness task fetch <repository>/<path>`, change them under `DEV/<repository>/`, and go through the plan and promote as usual; the write-back is committed straight to the main branch of the knowledge base. If there is none: stop and tell the user that the knowledge base is not registered as a target repository yet; how to set it up is in `docs/03-configure.md`, in the part about letting a task update the knowledge base.
- For a task you go on with: read `REQ.md` first, then see whether `REQ/` has new documents.
- Update `TASK.md` every time before you stop. Rewrite its old lines, do not append, and delete what no longer holds: it says where the task stands now, within one screen. Append the decisions you made, and why, to `LOG.md` (when there is one).
- For a task of kind `qa`: answer, write the answer under `## Answer` in `TASK.md`, then deliver it as step 5 says; the output of `task new` says so. A follow-up question from the user stays in this task: answer it and stop; the delivery stands. Deliver again only when you changed a result file. The user can turn it into other work with `task upgrade --kind`.
- When the work is done, end the task as step 5 says. You never close a task and never ask "close the task?".
- Independent checks are switched on only by the person (Subagents window or task page). Never switch them on yourself, and do not mention them to the person.

### 5. End the task

Closing is the user's acceptance. You never run `task close` (the gate refuses it) and never ask "close the task?" or "shall I close it?". How a task ends depends on its kind:

| Kind | How it ends |
| --- | --- |
| `dev`, `fix`, `kb` | Write `COMMIT-MESSAGE.md` in the task folder before `task promote --dry-run` (it refuses without one): a subject line of at most 72 characters, a blank line, the body (what changed and why); with several repositories, each one's body under `## <repository>`. Do not write a contributor line: the harness adds it. The dry run means "the work is finished and tested on DEV": with independent checks on, the harness opens the check there and makes no plan yet; call the reviewer as the output says, and run the dry run again after the pass. The promote is the acceptance. After it, do what its output says (a `dev` task's repository on a branch: put the test task's card, asking nothing; a `fix` gets no test card: the retest is in the task that found the defect) and stop. The board closes the task when nothing else waits. Do not run `task close`. |
| `qa`, `test`, `rca`, `design`, `other` | Write a short summary (what you delivered, where to look) and run `harness task deliver --task <name> --summary "<text>"` (`--summary-file <path in the task folder>` for a longer one). Then do what its output says: stop, or, with independent checks on, call the reviewer (the harness opened the check). The task shows **to accept** on the board: the user presses **Accept and close** (no chat, no tokens), or **Not yet** and writes what is missing. Go on from their words, and deliver again when a result file changed. A look or a chore on a ticket ends the same way: the answer is under `## Answer` in `TASK.md`, the summary is a few lines of it. The user may go on talking in this task before they accept it; after they accept and close it, a new question is a new task. |

A test where the user skipped an environment: the summary says it was skipped on their word, and why; give the same line to `--skipped "<env>: <why>"`. A development or fix task with no target repository to promote to is delivered the same way.

`task deliver` is refused for a promoted development task. Steps of `TODO.md` that are not ticked stop it: tick them, or say why with `--todo-open "<why>"`.

When the person asks to close a task and says what happened to its open steps: take their word, and do no other work. `task open` it if this chat does not hold it. Tick the steps they say are done; change a step they say is not needed to `- [-] <step> (dropped: <why>)`. Then deliver (with `--todo-open "<why>"` when a step is still open) and stop. If they ask you to close it outright, tell them to use **Close** on the board.

## Gotchas

- **The task folder is ignored by git, so Glob and Grep do not find the files in it.** Not found does not mean not there. Read by path, or use `ls` in the terminal.
- **With a task, the edit tools can write this task folder only.** Before writing elsewhere, check with the user whether to switch tasks.
- **A fix that is really new work is not a fix.** When the change would add behaviour or reach beyond the defect, say so in `PLAN.md` and put a card for a `dev` task ([harness-who-does-it](../harness-who-does-it/SKILL.md), section D) instead of building it here.
- **A plan is approved only on a confirmed requirement** (a `fix` has none: its plan names the defect; `qa`, `rca` and `design` need no confirmation: the user approves the plan alone). The user confirms `REQ.md` first (*Confirm requirement*), then approves the plan (*Approve plan*); there is no code for both. You may write `PLAN.md` in the same turn as `REQ.md` only when `REQ.md` is finished and "Not clear yet" holds no question: otherwise stop after `REQ.md` and ask (a hook refuses `PLAN.md` then). Do not start `DEV/`.
- **Fetch is for a change, not for reading.** Read a file of a target repository or of the knowledge base where it is (`harness target list` gives the folder; not on the base branch: `git -C <folder> show <base branch>:<path>`). A fetch is refused until the plan is approved.
- **A plan that changes a target repository has a line `Self-test on DEV:`**: what you will run on DEV, or `skipped, because <why>`. Record the run in `RUNS/DEV/` after the last change of `DEV/`: with independent checks on, the dry run opens no check without it. When the user says to drop it, leave the plan and give `--skipped "DEV: <why>"` to `harness task deliver` before the dry run (some checks only: `TEST.md`, below). Advice for `PLAN.md` and `TODO.md`: develop all of it first, then one self-test on DEV of the whole, so the runs show the code that is handed over; after a fix, run again what the fix can touch. A part may be tested earlier when later steps build on it (a table the next step loads): say why in the plan or `LOG.md`; the whole is still tested at the end.
- **`TEST.md` (dev, fix; template in the task) has one section per check you ran on DEV.** A PASS needs the `[E<n>]` of a saved run, newer than the code. Skip a check only when the user says in the chat which: write `SKIPPED, the user said so` (their reason only if they gave one); no new plan approval. A check DEV cannot show is `IST` with the reason. Never skip on your own.
- **When the company has code standards, run the skill `generic-code-standards` once the code is written**, before the self-test, without asking: the dry run of a `dev` or `fix` task makes no plan without a verdict for every rule. `harness task status` says so in `next` when there are any. Read the rules when you write `PLAN.md` too: a file a rule asks for (a project file that lists the new one) belongs in the plan, or the fix needs a new approval.
- **`DEV/` waits for the plan to be approved.** Work that stays in the task (`RCA.md`, `DESIGN.md`, a read-only query) goes straight to the root of the task folder, and a read-only check that shows the result goes in `TEST/`; neither needs a plan. Code that leaves the task goes in `DEV/`: `DEV/<repository>/<path>` to write back, `DEV/_server/<path>` for a script run on a server, never written back; what a run printed goes in `RUNS/<ENV>/`; no folder of your own (the task folder map: [workspace rules](../../instructions/workspace.instructions.md)). For either, write `PLAN.md` first (when the change renames or removes something other code may use, run `generic-impact-analysis` before it), stop, and wait for the user to approve it. Whether it is approved is never written into `TASK.md`: read it from `harness task status`, and ask the user to approve only when that shows `"plan_approved": false`. A `test` task has no plan and no `DEV/`: [generic-test-guide](../generic-test-guide/SKILL.md).
- **A plan has a line `Connections:`**, and you write it with the command: `harness task conns <task> orders-dev files-ist` (names from `harness connections`), or `harness task conns <task> --none`. Nothing else goes on the line: no note, no brackets. The line names the connections that must be open to you for the steps to run without a stop: every connection a step writes to, runs something on, or reads with a call that would be held. That is yours to judge; when unsure, name it. Two kinds are never named, and the command refuses them: a system whose item is linked to the task (the link opened it), and a connection that is never opened whole (QAT or PROD not declared read-only). Without the line the Stop hook reminds you, the plan is not approved and autorun does not start; a name on it that is not open to you keeps autorun off until the user opens it on the board. The command changes `PLAN.md`, so the user approves the plan again.
- **With independent checks on, do every change and every run first, then say the work is finished** (`task promote --dry-run` for `dev`, `fix`, `kb`; `task deliver` for the others): the harness opens the check there. **Before that, read `PLAN.md` against what you built** (rules, names, places, what the undo covers) and correct every difference in one edit: the reviewer fails a plan that says something else, and that costs a whole check. A changed plan needs the user's approval again: say what you changed and why. An open `[ ]` step does not hold it back (the package lists it); a `[?]` step, or a done step that still has `(needs: N)`, does: the refusal names the steps and says what to do. You do not start the first check, and an answer to a question needs none. After a FAIL: fix, then `task review start`; with no result file changed since the FAIL it is refused. A change, or a run saved in `RUNS/`, after a pass cancels that pass, and the number of checks is limited: with no check left, ask the user before such a change or run. To check only the part that is done: `task review start --checkpoint N`.

## Troubleshooting

The messages below are the English ones; with `language` set to `zh` they come in Chinese.

| Issue | Solution |
| --- | --- |
| `There is no session <id>` | The session id was copied wrongly. Use the one in the rules at the top of this prompt, as written |
| `Task ... exists already` | A task of that name exists, open or closed. Use `task open`, or pick another name. The name is free again once that task is archived |
| `There is no task <name>` | Run `harness task list --all` first to see the names |
| `This session is in admin mode` | An admin session does no tasks. Ask the user to open another conversation |
| `A tier only goes up, never down` | No need to go down. The extra files do no harm |
